"""Restricted scalar overload candidates for the syntax index. Never authorizes edits."""
import re

from csharp_method_candidates import SCALAR_TYPES, WIDENING


def text(node, raw, codec):
    return raw[node.start_byte:node.end_byte].decode(codec)



class ScalarSignature(list):
    def __init__(self, types, names, optional, generic_arity=0, modes=(), params=False, constraints=()):
        super().__init__(types)
        self.names = names
        self.optional = optional
        self.generic_arity = generic_arity
        self.modes = modes or [''] * len(types)
        self.params = params
        self.constraints = constraints


class InterpolatedStringValue(str):
    """String-shaped but still subject to target-typed interpolation conversion."""


def scalar_string_result(*operands):
    return InterpolatedStringValue('string') if any(isinstance(v, InterpolatedStringValue) for v in operands) else 'string'


class ScalarArguments(list):
    def __init__(self, types, names, type_arguments=(), modes=()):
        super().__init__(types)
        self.names = names
        self.type_arguments = type_arguments
        self.modes = modes or [''] * len(types)



def value_type(node, raw, codec, bindings, owner, context, aliases):
    if not node:
        return None
    if node.type == 'predefined_type':
        spelling = text(node, raw, codec)
        return spelling if spelling in SCALAR_TYPES or spelling == 'object' else None
    value = bindings.value_type(node, raw, codec, owner, context, aliases or {}) if bindings and owner else None
    if value == '@external::System.String':
        # The CLR nominal name and C# predefined keyword describe the
        # same overload type. Normalize only the exact resolved framework
        # identity; source String classes/aliases remain nominal.
        info = bindings.external_types.get('System.String', ())
        if (info and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                'System.String' not in bindings.types):
            return 'string'
    return value


def external_enum(value, bindings):
    if not value or not value.startswith('@external::'):
        return False
    info = bindings.external_types.get(value[11:])
    return bool(info and info[1][:1] == ('System.Enum',))


def known_enum(value, bindings):
    if not value or not bindings:
        return False
    return external_enum(value, bindings) or (value.startswith('@global::') and
        bindings.resolve(('', value[1:])) in bindings.enum_members)


def open_external_parameter(node, raw, codec, bindings, owner, context, aliases, generic_names, depth=0):
    """Represent open method slots in a known external constructed class."""
    if depth > 8:
        return None
    name = node if node.type == 'generic_name' else node.child_by_field_name('name')
    if not name or name.type != 'generic_name':
        return None
    identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
    arguments = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
    if not identifier or not arguments:
        return None
    parts = [c for c in arguments.named_children if c.type != 'comment']
    spelling = raw[node.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
    if bindings.scoped_type(spelling, owner, context, len(parts)):
        return None
    definition = bindings.scoped_type(spelling, owner, context, len(parts), external=True)
    if not definition:
        return None
    kind = bindings.external_types[definition][0]
    enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
    # Admit only the exact open, single-slot framework sequence interface;
    # arbitrary interfaces and nested open interface templates stay opaque.
    if kind != 'class' and not (definition == enumerable and kind == 'interface' and
                                len(parts) == 1 and parts[0].type == 'identifier' and
                                text(parts[0], raw, codec).removeprefix('@') in generic_names):
        return None
    values, has_parameter = [], False
    for part in parts:
        spelling = text(part, raw, codec).removeprefix('@')
        if part.type == 'identifier' and spelling in generic_names:
            values.append('#~' + str(generic_names.index(spelling)))
            has_parameter = True
        else:
            value = value_type(part, raw, codec, bindings, owner, context, aliases)
            if not value and part.type in ('generic_name', 'qualified_name'):
                value = open_external_parameter(part, raw, codec, bindings, owner, context, aliases,
                                                generic_names, depth + 1)
                if value:
                    has_parameter = True
            if not value:
                return None
            values.append(value[1:] if value.startswith('@') else '#' + value)
    return '@external::' + definition + '<' + ','.join(values) + '>' if has_parameter else None


def open_class_pair_type(node, raw, codec, bindings, owner, context, aliases):
    """The exact CLR KeyValuePair of the caller's two class slots."""
    from csharp_receiver_binding import generic_parts
    if (not node or node.type not in ('generic_name', 'qualified_name') or not bindings or not owner):
        return None
    slots = bindings.type_parameters.get(owner, ())
    if len(slots) != 2 or owner not in bindings.classes:
        return None
    value = bindings.external_value_type(node, raw, codec, owner, context, aliases or {}, allow_open=True)
    pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
    parts = generic_parts(value) if value else None
    if (not parts or parts[0] != '@external::' + pair or tuple(parts[1]) != tuple('!' + slot for slot in slots) or
            pair in bindings.types or bindings.external_types.get(pair, (None,))[0] != 'struct'):
        return None
    return value


def scalar_signature(method, raw, codec, allow_static=False, allow_generic=False, bindings=None, owner=None, aliases=None,
                     extension=False, allow_constraints=False):
    if any(c.type == 'explicit_interface_specifier' or
           c.type == 'type_parameter_constraints_clause' and not allow_constraints or
           c.type == 'type_parameter_list' and not allow_generic or
           not allow_static and c.type == 'modifier' and text(c, raw, codec) == 'static' for c in method.named_children):
        return None
    parameters = method.child_by_field_name('parameters')
    if not parameters:
        return None
    type_parameters = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    generic_names = [text(name, raw, codec).removeprefix('@') for p in type_parameters.named_children
                     if p.type == 'type_parameter' and (name := p.child_by_field_name('name'))] if type_parameters else []
    constraints = []
    for clause in (c for c in method.named_children if c.type == 'type_parameter_constraints_clause'):
        children = [c for c in clause.named_children if c.type != 'comment']
        if not bindings or not owner or not children or text(children[0], raw, codec) not in generic_names:
            return None
        index = generic_names.index(text(children[0], raw, codec))
        base, constructor = None, False
        for item in children[1:]:
            parts = item.named_children
            if item.type != 'type_parameter_constraint':
                return None
            # Tree-sitter represents class/struct constraints as unnamed
            # tokens. Keep these separate from nominal base constraints.
            tokens = [c.type for c in item.children if c.type != 'comment']
            if not parts and tokens in (['class'], ['struct']):
                if base:
                    return None
                base = tokens[0]
                continue
            if len(parts) != 1:
                return None
            if parts[0].type == 'constructor_constraint':
                constructor = True
            else:
                if base:
                    return None
                base = value_type(parts[0], raw, codec, bindings, owner, method, aliases)
                if not base or not base.startswith('@'):
                    return None
        constraints.append((index, base, constructor))
    result, names, optional, modes = [], [], [], []
    has_params = any(c.type == 'params' for c in parameters.children)
    items = [c for c in parameters.named_children if c.type == 'parameter']
    for index, parameter in enumerate(items):
        modifiers = [text(c, raw, codec) for c in parameter.named_children if c.type == 'modifier']
        if (index == 0 and modifiers == ['this'] and (extension or allow_static and
                any(c.type == 'modifier' and text(c, raw, codec) == 'static' for c in method.named_children))):
            # Extension declarations are also ordinary static methods when
            # called via the declaring class or an unqualified static call.
            modifiers = []
        if modifiers == ['params']:
            has_params = True
            modifiers = []
        if modifiers and (len(modifiers) != 1 or modifiers[0] not in ('ref', 'out', 'in')):
            return None
        modes.append(modifiers[0] if modifiers else '')
        kind, name = parameter.child_by_field_name('type'), parameter.child_by_field_name('name')
        if not kind or not name:
            return None
        spelling = text(kind, raw, codec).removeprefix('@') if kind.type == 'identifier' else None
        value = '~' + str(generic_names.index(spelling)) if spelling in generic_names else value_type(
            kind, raw, codec, bindings, owner, method, aliases)
        if not value and generic_names and bindings and owner:
            value = open_external_parameter(kind, raw, codec, bindings, owner, method, aliases, generic_names)
        if not value and not generic_names and bindings and owner:
            value = open_class_pair_type(kind, raw, codec, bindings, owner, method, aliases)
        if not value and has_params and kind.type == 'array_type' and kind.child_by_field_name('rank') and (
                text(kind.child_by_field_name('rank'), raw, codec) == '[]'):
            value = '?[]'
        if not value and bindings and owner:
            reference = bindings.reference(kind, owner, method, raw, codec, aliases or {})
            if reference and reference[1].startswith('!'):
                value = reference[1]
        if not value:
            return None
        result.append(value)
        names.append(text(name, raw, codec).removeprefix('@'))
        optional.append(any(c.type == '=' for c in parameter.children))
    # The grammar also represents a trailing params declaration directly on
    # the parameter list instead of as a parameter node.
    if has_params and len(result) == len(items) and not (items and any(
            c.type == 'modifier' and text(c, raw, codec) == 'params' for c in items[-1].named_children)):
        kind, name = parameters.child_by_field_name('type'), parameters.child_by_field_name('name')
        value = value_type(kind, raw, codec, bindings, owner, method, aliases)
        if not value and kind and kind.type == 'array_type' and kind.child_by_field_name('rank') and (
                text(kind.child_by_field_name('rank'), raw, codec) == '[]'):
            value = '?[]'
        if not value or not value.endswith('[]') or not name:
            return None
        result.append(value)
        names.append(text(name, raw, codec).removeprefix('@'))
        optional.append(True)
        modes.append('')
    if has_params and (not result or not result[-1].endswith('[]')):
        return None
    return ScalarSignature(result, names, optional, len(generic_names), modes, has_params, constraints)


def method_has_return_only_type_parameter(method, raw, codec):
    """A method slot absent from every formal cannot be implicitly inferred."""
    generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    parameters = method.child_by_field_name('parameters')
    if not generic or not parameters or method.has_error:
        return False
    names = {text(name, raw, codec).removeprefix('@') for row in generic.named_children
             if row.type == 'type_parameter' and (name := row.child_by_field_name('name'))}
    if not names or any(not name.isascii() or '\\' in name for name in names):
        return False
    pending = [parameters]
    while pending and names:
        node = pending.pop()
        if node.type == 'identifier':
            spelling = text(node, raw, codec).removeprefix('@')
            # Escapes and non-ASCII identifier formatting can change the
            # compiler's identifier identity. Raw syntax cannot prove that
            # a type parameter is absent when such a formal is present.
            if not spelling.isascii() or '\\' in spelling:
                return False
            names.discard(spelling)
        pending.extend(node.named_children)
    return bool(names)


def scalar_inference_blockers(method, raw, codec, bindings, owner):
    """Find type parameters inferable only through an external generic class."""
    generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    parameters = method.child_by_field_name('parameters')
    if not generic or not parameters or any(c.type == 'params' for c in parameters.children):
        return ()
    names = {text(n, raw, codec).removeprefix('@') for p in generic.named_children
             if (n := p.child_by_field_name('name'))}
    occurrences = {name: set() for name in names}
    classes = set()
    for index, parameter in enumerate(c for c in parameters.named_children if c.type == 'parameter'):
        kind = parameter.child_by_field_name('type')
        if not kind:
            continue
        pending = [kind]
        while pending:
            node = pending.pop()
            pending.extend(node.named_children)
            if node.type == 'identifier':
                spelling = text(node, raw, codec).removeprefix('@')
                if spelling in occurrences:
                    occurrences[spelling].add(index)
        name = kind if kind.type == 'generic_name' else kind.child_by_field_name('name')
        if not name or name.type != 'generic_name':
            continue
        identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
        arguments = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
        if not identifier or not arguments:
            continue
        spelling = raw[kind.start_byte:identifier.end_byte].decode(codec)
        arity = len([c for c in arguments.named_children if c.type != 'comment'])
        if bindings.scoped_type(spelling, owner, method, arity):
            continue
        definition = bindings.scoped_type(spelling, owner, method, arity, external=True)
        if definition and bindings.external_types[definition][0] == 'class':
            classes.add(index)
    return tuple(sorted(next(iter(indices)) for indices in occurrences.values()
                        if len(indices) == 1 and indices <= classes))


def scalar_cannot_infer(arguments, blockers):
    if arguments is None or getattr(arguments, 'type_arguments', ()) or any(getattr(arguments, 'names', ())) or any(
            getattr(arguments, 'modes', ())):
        return False
    return any(index < len(arguments) and arguments[index] in SCALAR_TYPES | {'object', 'null'} for index in blockers)


def numeric_literal_type(kind, spelling):
    """Identify only numeric literals with a supported unambiguous scalar type."""
    if kind == 'integer_literal' and len(spelling) <= 32:
        spelling = spelling.replace('_', '')
        match = re.fullmatch(r'(0[xX][0-9a-fA-F]+|0[bB][01]+|[0-9]+)([lL]?)', spelling)
        if not match:
            return None
        digits, suffix = match.groups()
        base = 16 if digits[:2].lower() == '0x' else 2 if digits[:2].lower() == '0b' else 10
        number = int(digits[2:] if base != 10 else digits, base)
        return ('long' if number <= 9223372036854775807 else None) if suffix else (
            'int' if number <= 2147483647 else None)
    if kind == 'real_literal' and re.fullmatch(
            r'(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?[fFdDmM]?', spelling):
        return {'f': 'float', 'm': 'decimal'}.get(spelling[-1].lower(), 'double')
    return None


def numeric_expression_type(node, operand_type, allow_string=False):
    """Built-in primitive arithmetic, optionally including string concatenation."""
    # char is promoted to int. Other small/unsigned and lifted types are
    # deliberately outside this restricted primitive set.
    order = ('int', 'long', 'float', 'double', 'decimal')

    def promoted(kind):
        return 'int' if kind == 'char' else kind if kind in order else None

    if node.type == 'prefix_unary_expression':
        values = [c for c in node.named_children if c.type != 'comment']
        if len(values) == 1 and node.children[0].type in ('+', '-'):
            return promoted(operand_type(values[0]))
        return None
    if node.type != 'binary_expression':
        return None
    operator = node.child_by_field_name('operator')
    if not operator or operator.type not in ('+', '-', '*', '/', '%'):
        return None
    operands = [node.child_by_field_name(name) for name in ('left', 'right')]
    if not all(operands):
        return None
    left, right = (operand_type(operand) for operand in operands)
    if (allow_string and operator.type == '+' and 'string' in (left, right) and
            all(kind in SCALAR_TYPES | {'object'} for kind in (left, right))):
        return 'string'
    left, right = promoted(left), promoted(right)
    if not left or not right:
        return None
    if 'decimal' in (left, right) and set((left, right)) & {'float', 'double'}:
        return None
    return max((left, right), key=order.index)


def homogeneous_implicit_array(node, expression_type):
    """Infer an exact vector only when every initializer has one scalar type."""
    if node.type != 'implicit_array_creation_expression' or node.has_error:
        return None
    children = [c for c in node.children if c.type != 'comment']
    if [c.type for c in children] != ['new', '[', ']', 'initializer_expression']:
        return None
    values = [expression_type(c) for c in children[-1].named_children if c.type != 'comment']
    if values and values[0] in SCALAR_TYPES | {'object'} and all(value == values[0] for value in values):
        return values[0] + '[]'
    return None


def coalesce_throw_left(node, raw, codec):
    """The right throw expression has no value or competing conversion."""
    if not node or node.type != 'binary_expression' or node.has_error:
        return None
    operator, right = node.child_by_field_name('operator'), node.child_by_field_name('right')
    if operator and text(operator, raw, codec) == '??' and right and right.type == 'throw_expression':
        return node.child_by_field_name('left')
    return None


def positional_literal_arguments(invocation, raw, codec, scoped_value=None, out_value=None,
                                 type_arguments=None, typed_value=None, allow_named=False, out_identifier=None,
                                 allow_tuple=False, ref_identifier=None, allow_element=False, invocation_value=None, allow_coalesce_throw=False, binary_value=None):
    """Literal arguments, optionally with separately proved scoped values/names."""
    function = invocation.child_by_field_name('function')
    if function and function.type in ('member_access_expression', 'member_binding_expression'):
        function = function.child_by_field_name('name')
    if function and function.type == 'generic_name' and not type_arguments:
        return None
    arguments = (invocation.child_by_field_name('subscript') if invocation.type == 'element_access_expression'
                 else next((c for c in invocation.named_children if c.type == 'argument_list'), None)
                 if invocation.type == 'constructor_initializer' else invocation.child_by_field_name('arguments'))
    if not arguments:
        return None

    def literal(node):
        if allow_tuple and node.type == 'tuple_expression':
            from csharp_receiver_binding import scalar_tuple_reference
            reference = scalar_tuple_reference(node, '', raw, codec, literal)
            return '@' + reference[1] if reference else None
        if node.type == 'parenthesized_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            return literal(children[0]) if len(children) == 1 else None
        if node.type == 'prefix_unary_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            if (node.children[0].type in ('+', '-') and len(children) == 1 and
                    children[0].type in ('integer_literal', 'real_literal')):
                return literal(children[0])
            return None
        if allow_coalesce_throw:
            left = coalesce_throw_left(node, raw, codec)
            if left:
                value = literal(left)
                return value if value in ('string', 'object') else None
        if node.type == 'implicit_array_creation_expression':
            return homogeneous_implicit_array(node, literal)
        if invocation_value and node.type == 'invocation_expression':
            return invocation_value(node)
        if binary_value and node.type == 'binary_expression':
            return binary_value(node)
        if scoped_value and (node.type in ('identifier', 'member_access_expression', 'this') or
                             allow_element and node.type == 'element_access_expression'):
            return scoped_value(node)
        if typed_value and node.type in ('object_creation_expression', 'cast_expression', 'array_creation_expression'):
            return typed_value(node)
        if node.type == 'null_literal':
            return 'null'
        spelling = text(node, raw, codec)
        if node.type in ('integer_literal', 'real_literal'):
            return numeric_literal_type(node.type, spelling)
        kind = {'string_literal': 'string', 'verbatim_string_literal': 'string', 'raw_string_literal': 'string',
                'boolean_literal': 'bool', 'character_literal': 'char'}.get(node.type)
        return None if kind == 'string' and spelling.lower().endswith('u8') else kind

    result, modes, names = [], [], []
    for argument in arguments.named_children:
        if argument.type == 'comment':
            continue
        if argument.type != 'argument':
            return None
        name = argument.child_by_field_name('name')
        if name and not allow_named:
            return None
        children = [c for c in argument.children if c.type != 'comment' and c != name and
                    not (name and c.type == ':')]
        names.append(text(name, raw, codec).removeprefix('@') if name else None)
        if (out_value and len(children) == 2 and children[0].type == 'out' and
                children[1].type == 'declaration_expression'):
            kind = out_value(children[1])
            modes.append('out')
        elif (out_identifier and len(children) == 2 and children[0].type == 'out' and
                children[1].type == 'identifier'):
            kind = out_identifier(children[1])
            modes.append('out')
        elif (ref_identifier and len(children) == 2 and children[0].type == 'ref' and
                children[1].type == 'identifier'):
            kind = ref_identifier(children[1])
            modes.append('ref')
        elif len(children) == 1 and (children[0].is_named or children[0].type == 'this'):
            kind = literal(children[0])
            modes.append('')
        else:
            return None
        if kind is None:
            return None
        result.append(kind)
    return ScalarArguments(result, names, type_arguments or (), modes) if any(names) or any(modes) or type_arguments else result


def captured_tuple_argument_type(spelling, method, owner, raw, codec, bindings, aliases):
    """A local function's explicitly typed, preceding outer tuple local."""
    from csharp_receiver_binding import local_names, static_scope
    if method.type != 'local_function_statement' or static_scope(method, raw, codec):
        return None
    names = local_names(method, raw, codec)
    if names is None or spelling in names:
        return None
    current = method.parent
    while current:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'query_expression', 'for_statement', 'foreach_statement', 'using_statement',
                            'catch_clause', 'switch_statement'):
            return None
        if current.type == 'block':
            entry = bindings.local_declarations(current, raw, codec).get(spelling)
            if entry:
                statement, declaration, variables, _ = entry
                kind = declaration.child_by_field_name('type')
                if (statement.end_byte > method.start_byte or len(variables) != 1 or
                        not kind or kind.type != 'tuple_type' or
                        any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                    return None
                return value_type(kind, raw, codec, bindings, owner, method, aliases)
        if current.type in ('method_declaration', 'constructor_declaration', 'property_declaration'):
            return None
        current = current.parent
    return None


def scoped_using_object_arguments(invocation, method, raw, codec, bindings, owner, aliases, receiver_reference):
    """Prove object parameters or exact direct source parameter getters on a using-resource receiver.

    Object vectors retain the deferred nearest typed source-group proof.
    Getter vectors retain exact positional argument types for overload selection.
    """
    if method.type != 'method_declaration' or method.has_error or invocation.has_error:
        return None
    function = invocation.child_by_field_name('function')
    if not function or function.type != 'member_access_expression':
        return None
    receiver, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier':
        return None
    resource, current = None, invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'for_statement', 'foreach_statement', 'while_statement', 'do_statement',
                            'catch_clause', 'query_expression'):
            return None
        if current.type == 'using_statement' and resource is None:
            resource = current
        current = current.parent
    if current != method or resource is None:
        return None
    body = resource.child_by_field_name('body')
    declaration = next((c for c in resource.named_children if c.type == 'variable_declaration'), None)
    if not body or not body.start_byte <= invocation.start_byte < body.end_byte or not declaration:
        return None
    kind = declaration.child_by_field_name('type')
    variables = [c for c in declaration.named_children if c.type == 'variable_declarator']
    if not kind or kind.type == 'implicit_type' or len(variables) != 1:
        return None
    name = variables[0].child_by_field_name('name')
    initializer = next((c for c in variables[0].named_children if c != name and c.type != 'comment'), None)
    if (not name or text(name, raw, codec).removeprefix('@') != text(receiver, raw, codec).removeprefix('@') or
            not initializer or initializer.type != 'object_creation_expression'):
        return None
    declared = bindings.reference(kind, owner, method, raw, codec, aliases or {})
    created = bindings.reference(initializer.child_by_field_name('type'), owner, method, raw, codec, aliases or {})
    receiver_owner = bindings.resolve(receiver_reference)
    if (receiver_owner not in bindings.classes or bindings.type_parameters.get(receiver_owner) or
            bindings.resolve(declared) != receiver_owner or bindings.resolve(created) != receiver_owner or
            '<' in receiver_reference[1]):
        return None
    parameters = method.child_by_field_name('parameters')
    explicit_parameters = {}
    object_parameters = set()
    for parameter in parameters.named_children if parameters else ():
        if parameter.type != 'parameter' or any(c.type == 'modifier' for c in parameter.named_children):
            continue
        pname, pkind = parameter.child_by_field_name('name'), parameter.child_by_field_name('type')
        if pname and pkind:
            spelling = text(pname, raw, codec).removeprefix('@')
            if spelling in explicit_parameters:
                return None
            explicit_parameters[spelling] = bindings.reference(pkind, owner, method, raw, codec, aliases or {})
            if pkind.type == 'predefined_type' and text(pkind, raw, codec) == 'object':
                object_parameters.add(spelling)
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if not rows or any(row.type != 'argument' for row in rows):
        return None
    operands = []
    for row in rows:
        named = row.child_by_field_name('name')
        parts = [c for c in row.children if c != named and c.type not in ('comment', ':')]
        if len(parts) != 1:
            return None
        operands.append(parts[0])
    object_vector = len(rows) <= 2 and all(operand.type == 'identifier' for operand in operands)
    getter_vector = all(operand.type == 'member_access_expression' and not row.child_by_field_name('name')
                        for row, operand in zip(rows, operands))
    if not object_vector and not getter_vector:
        return None

    def operand_value(node):
        root_node = node if object_vector else node.child_by_field_name('expression')
        if not root_node or root_node.type != 'identifier':
            return None
        spelling = text(root_node, raw, codec).removeprefix('@')
        declared = explicit_parameters.get(spelling)
        root = bindings.receiver(root_node, method, owner, raw, codec, aliases or {})
        reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not declared or not reference:
            return None
        if object_vector:
            return 'object' if spelling in object_parameters and declared[1] == reference[1] == '#object' else None
        target = bindings.resolve(declared)
        member = node.child_by_field_name('name')
        if (not member or member.type != 'identifier' or target not in bindings.classes or
                bindings.type_parameters.get(target) or bindings.resolve(reference) != target or
                any(c in declared[1] + reference[1] for c in '<!~?[')):
            return None
        member_name = text(member, raw, codec).removeprefix('@')
        value = bindings.scalar_member(target, member_name, owner, False, reference)
        return value if type(value) is str and value in SCALAR_TYPES else None

    values = positional_literal_arguments(invocation, raw, codec, scoped_value=operand_value, allow_named=True)
    if values is None or not all(value in SCALAR_TYPES | {'object'} for value in values):
        return None
    if getter_vector:
        result = ScalarArguments(values, [None] * len(values))
        result.using_resource_getters = True
        return result
    return values


def typed_nearest_object_arguments_match(signature, arguments):
    """Only identity/reference/boxing of static scalar values into object slots."""
    if (not isinstance(signature, ScalarSignature) or not arguments or signature.generic_arity or
            signature.params or any(signature.modes) or any(getattr(arguments, 'modes', ())) or
            getattr(arguments, 'type_arguments', ()) or
            any(type(value) is not str or value not in SCALAR_TYPES | {'object'} for value in arguments)):
        return False
    names = getattr(arguments, 'names', ()) or [None] * len(arguments)
    if len(names) != len(arguments):
        return False
    positions, named_out_of_order = [], False
    for i, name in enumerate(names):
        if name:
            if name not in signature.names:
                return False
            position = signature.names.index(name)
            named_out_of_order |= position != i
        else:
            if named_out_of_order:
                return False
            position = i
        if position in positions or position >= len(signature) or signature[position] != 'object':
            return False
        positions.append(position)
    return all(optional or i in positions for i, optional in enumerate(signature.optional))


def type_shadow_array_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Exact two strings and one external vector from explicitly typed lexical values."""
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if len(rows) != 3 or any(row.type != 'argument' for row in rows):
        return None
    operands = [[c for c in row.children if c.type != 'comment'] for row in rows]
    if any(len(parts) != 1 or parts[0].type != 'identifier' for parts in operands):
        return None
    operands = [parts[0] for parts in operands]
    blocks, current = [], invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'for_statement', 'foreach_statement', 'using_statement', 'switch_statement', 'query_expression'):
            return None
        if current.type == 'block':
            blocks.append(current)
        current = current.parent
    if current != method:
        return None
    parameters = method.child_by_field_name('parameters')
    if not parameters:
        return None
    declared = {}
    pending = [method]
    while pending:
        item = pending.pop()
        if item.type in ('parameter', 'variable_declarator', 'type_parameter', 'catch_declaration',
                         'declaration_expression', 'declaration_pattern', 'local_function_statement',
                         'foreach_statement', 'parameter_list'):
            if item.type != 'parameter_list' or any(c.type == 'params' for c in item.children):
                name = item.child_by_field_name('left' if item.type == 'foreach_statement' else 'name')
                if name and name.type == 'identifier':
                    declared.setdefault(text(name, raw, codec), []).append(item)
        if item.type in ('query_expression', 'recursive_pattern', 'var_pattern', 'tuple_pattern', 'implicit_parameter'):
            return None
        pending.extend(item.named_children)
    values = []
    for i, operand in enumerate(operands):
        spelling = text(operand, raw, codec)
        matches = declared.get(spelling, ())
        if len(matches) != 1:
            return None
        declaration = matches[0]
        kind = None
        if declaration.type == 'variable_declarator':
            entry = next((bindings.local_declarations(b, raw, codec).get(spelling) for b in blocks
                          if spelling in bindings.local_declarations(b, raw, codec)), None)
            if (not entry or entry[3] != declaration or entry[0].end_byte > operand.start_byte or
                    any(c.type not in ('variable_declaration', ';') for c in entry[0].children)):
                return None
            kind = entry[1].child_by_field_name('type')
        elif declaration.type == 'parameter' and declaration.parent == parameters and not any(
                c.type == 'modifier' and text(c, raw, codec) != 'params' for c in declaration.named_children):
            kind = declaration.child_by_field_name('type')
        elif declaration == parameters and any(c.type == 'params' for c in parameters.children):
            kind = parameters.child_by_field_name('type')
        if not kind:
            return None
        value = value_type(kind, raw, codec, bindings, owner, method, aliases)
        if i < 2:
            if value != 'string':
                return None
        elif (kind.type != 'array_type' or not value or not value.startswith('@external::') or
              not value.endswith('[]') or value[11:-2] in bindings.types or
              bindings.external_types.get(value[11:-2], (None,))[0] != 'class'):
            return None
        values.append(value)
    return values


def open_caller_parameter(node, method, raw, codec, bindings, owner, aliases, slot):
    """An exact open constructed parameter, not an inferred concrete caller type."""
    if not node or node.type != 'identifier':
        return None
    name = text(node, raw, codec).removeprefix('@')
    parameters = method.child_by_field_name('parameters')
    matches = [p for p in parameters.named_children if p.type == 'parameter' and
               (n := p.child_by_field_name('name')) and text(n, raw, codec).removeprefix('@') == name] if parameters else []
    if len(matches) != 1:
        return None
    modifiers = [text(c, raw, codec) for c in matches[0].named_children if c.type == 'modifier']
    first = next((p for p in parameters.named_children if p.type == 'parameter'), None)
    if modifiers and not (modifiers == ['this'] and matches[0] == first and
                          any(c.type == 'modifier' and text(c, raw, codec) == 'static' for c in method.named_children)):
        return None
    kind = matches[0].child_by_field_name('type')
    value = open_external_parameter(kind, raw, codec, bindings, owner, method, aliases, [slot]) if kind else None
    if not value:
        return None
    pending = [method]
    while pending:
        current = pending.pop()
        if current != matches[0] and current.type in (
                'parameter', 'variable_declarator', 'type_parameter', 'catch_declaration',
                'declaration_expression', 'declaration_pattern', 'local_function_statement', 'foreach_statement'):
            n = current.child_by_field_name('left' if current.type == 'foreach_statement' else 'name')
            if n and text(n, raw, codec).removeprefix('@') == name:
                return None
        if current.type in ('query_expression', 'recursive_pattern', 'var_pattern', 'tuple_pattern'):
            if re.search(r'\b' + re.escape(name) + r'\b', text(current, raw, codec)):
                return None
        if current.type == 'implicit_parameter' and text(current, raw, codec).removeprefix('@') == name:
            return None
        pending.extend(current.named_children)
    return value


def open_caller_external_class_chain(value, bindings):
    """Exact class definition ancestry for an open nominal CLI signature."""
    from csharp_receiver_binding import generic_parts
    parts = generic_parts(value[11:]) if value.startswith('@external::') else None
    if not parts:
        return None
    name = parts[0]
    seen = set()
    while name and name not in seen:
        info = bindings.external_types.get(name)
        if (not info or info[0] != 'class' or name in bindings.types or
                len(info) <= 14 or info[14] is not False):
            return None
        seen.add(name)
        if name == 'System.Object':
            return seen if not info[1] else None
        name = info[1][0] if info[1] else None
    return None


def exact_open_sequence_identity(value, bindings):
    """A verified exact open IEnumerable<method-slot-0> identity."""
    enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
    info = bindings.external_types.get(enumerable)
    parent = bindings.external_types.get('System.Collections.IEnumerable')
    return bool(value == '@external::' + enumerable + '<#~0>' and
                info and info[0] == 'interface' and tuple(info[1]) == ('System.Collections.IEnumerable',) and
                parent and parent[0] == 'interface' and not parent[1] and
                enumerable not in bindings.types and 'System.Collections.IEnumerable' not in bindings.types)


def open_caller_nominal_result(node, method, raw, codec, bindings, owner, aliases, slot):
    """Unique same-owner source call from an open parameter's closed CLI getter."""
    from csharp_receiver_binding import generic_parts, possible_shadows, static_scope
    f = node.child_by_field_name('function')
    args = node.child_by_field_name('arguments')
    if (not f or f.type != 'identifier' or not args or node.has_error or bindings.static_imports(method)):
        return None
    name = text(f, raw, codec).removeprefix('@')
    hierarchy = bindings.source_hierarchy(owner)
    if (not hierarchy or name in possible_shadows(method, raw, codec) or any(
            t in bindings.incomplete_type_bases or (t, name) in bindings.members or
            (t, name) in bindings.nested_names or
            t != owner and ((t, name) in bindings.scalar_members or (t, name) in bindings.method_returns) for t in hierarchy)):
        return None
    rows = bindings.nominal_result_methods.get((owner, name))
    if not rows or len(rows) != 1:
        return None
    row = rows[0]
    if row is None:
        row = bindings.same_owner_static_nominal_methods.get((owner, name))
    elif static_scope(method, raw, codec):
        return None
    if row is None:
        return None
    signature, result, _ = row
    result_owner = bindings.resolve(('', result[1:]))
    if result_owner not in bindings.classes or bindings.type_parameters.get(result_owner):
        return None
    parts = [c for c in args.named_children if c.type != 'comment']
    if len(parts) != 1 or parts[0].type != 'argument':
        return None
    values = [c for c in parts[0].children if c.type != 'comment']
    if len(values) != 1 or values[0].type != 'member_access_expression':
        return None
    receiver, member = values[0].child_by_field_name('expression'), values[0].child_by_field_name('name')
    if not member or member.type != 'identifier':
        return None
    operand = open_caller_parameter(receiver, method, raw, codec, bindings, owner, aliases, slot)
    if not operand or not open_caller_external_class_chain(operand, bindings):
        return None
    reference = generic_parts(operand[11:])
    current = reference[0]
    getter = text(member, raw, codec).removeprefix('@')
    seen = set()
    while current and current not in seen:
        info = bindings.external_types[current]
        seen.add(current)
        if getter in info[2]:
            value = info[24].get(getter) if len(info) > 24 and isinstance(info[24], dict) else None
            if (not value or not value.startswith('@external::') or
                    value[11:] not in bindings.external_types or list(signature) != [value] or
                    signature.generic_arity or signature.params or any(signature.modes)):
                return None
            return result if bindings.conversion_safe([value, result]) else None
        current = info[1][0] if info[1] else None
    return None


def implicit_open_caller_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """Infer a callee slot from an exactly declared open constructed parameter."""
    function = invocation.child_by_field_name('function')
    if (not function or method.type != 'method_declaration' or invocation.has_error or method.has_error):
        return None
    target = owner
    if function.type == 'member_access_expression':
        receiver = function.child_by_field_name('expression')
        member = function.child_by_field_name('name')
        if not receiver or receiver.type not in ('identifier', 'member_access_expression') or not member:
            return None
        ref = bindings.explicit_generic_instance_reference(receiver, method, owner, raw, codec, aliases or {})
        target = bindings.resolve(ref)
        function = member
    if (function.type != 'identifier' or target not in bindings.classes or bindings.type_parameters.get(target)):
        return None
    generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    slots = [p.child_by_field_name('name') for p in generic.named_children if p.type == 'type_parameter'] if generic else []
    if len(slots) != 1 or not slots[0] or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', text(slots[0], raw, codec)):
        return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'for_statement', 'foreach_statement', 'catch_clause', 'query_expression'):
            return None
        current = current.parent
    if current != method:
        return None
    caller = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                              bindings=bindings, owner=owner, aliases=aliases, allow_constraints=True)
    if caller is None or len(caller.constraints) != 1:
        return None
    index, base, constructor = caller.constraints[0]
    if (index != 0 or constructor or not base or base != 'class' and not (
            base.startswith('@global::') and not any(c in base for c in ('!', '~', '?', '<', chr(96))) and
            bindings.resolve(('', base[1:])) in bindings.classes)):
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    parts = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
    if len(parts) != 1 or parts[0].type != 'identifier':
        return None
    value = open_caller_parameter(parts[0], method, raw, codec, bindings, owner, aliases, text(slots[0], raw, codec))
    if not value or value.count('#~0') != 1 or not (
            open_caller_external_class_chain(value, bindings) or exact_open_sequence_identity(value, bindings)):
        return None
    result = ScalarArguments([value], [None])
    result.implicit_open_caller = True
    result.caller_generic_constraint = caller.constraints[0]
    result.caller_generic_target = target
    return result


def class_slot_explicit_instance_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Forward a proved class-constrained class slot to a created source receiver."""
    from csharp_receiver_binding import static_scope
    function = invocation.child_by_field_name('function')
    if (not function or function.type != 'member_access_expression' or invocation.has_error or method.has_error or
            method.type != 'method_declaration' or owner not in bindings.classes or '+' in owner or
            any(c.type == 'type_parameter_list' for c in method.named_children) or static_scope(method, raw, codec)):
        return None
    receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if not receiver or receiver.type != 'object_creation_expression' or receiver.has_error or not name or name.type != 'generic_name':
        return None
    slots = bindings.type_parameters.get(owner, ())
    actuals = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
    actual = [c for c in actuals.named_children if c.type != 'comment'] if actuals else []
    if (len(slots) != 1 or len(actual) != 1 or actual[0].type != 'identifier' or
            not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', slots[0]) or text(actual[0], raw, codec) != slots[0]):
        return None
    declaration = method.parent.parent
    if not declaration or declaration.type != 'class_declaration':
        return None
    clauses = [c for c in declaration.named_children if c.type == 'type_parameter_constraints_clause']
    parts = [c for c in clauses[0].named_children if c.type != 'comment'] if len(clauses) == 1 else []
    if (len(parts) != 2 or parts[0].type != 'identifier' or text(parts[0], raw, codec) != slots[0] or
            parts[1].type != 'type_parameter_constraint' or
            [c.type for c in parts[1].children if c.type != 'comment'] != ['class']):
        return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'for_statement', 'foreach_statement', 'using_statement', 'catch_clause', 'query_expression'):
            return None
        current = current.parent
    if current != method:
        return None
    reference = bindings.explicit_generic_instance_reference(receiver, method, owner, raw, codec, aliases or {})
    target = bindings.resolve(reference)
    identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
    if (not identifier or target not in bindings.classes or bindings.type_parameters.get(target) or
            not reference or any(c in reference[1] for c in ('!', '~', '?', '<', '[', chr(96)))):
        return None
    spelling = text(identifier, raw, codec).removeprefix('@')
    group = bindings.generic_source_methods.get((target, spelling), ())
    if len(group) != 1 or (target, spelling) in bindings.members or (target, spelling) in bindings.nested_names:
        return None
    arity, _, signature, _, public, static = group[0]
    if (arity != 1 or not signature or not public or static or signature.params or any(signature.modes) or
            any(c != (0, 'class', False) for c in signature.constraints)):
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if len(rows) != len(signature) or len(rows) != 2:
        return None
    values = []
    for row in rows:
        operands = [c for c in row.children if c.type != 'comment'] if row.type == 'argument' else []
        if len(operands) != 1:
            return None
        operand = operands[0]
        if operand.type == 'member_access_expression':
            value = bindings.linq_source_member_value(operand, method, owner, raw, codec, aliases or {})
            if value not in SCALAR_TYPES | {'object'}:
                return None
        elif operand.type == 'identifier':
            root = bindings.receiver(operand, method, owner, raw, codec, aliases or {})
            ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
            nominal = bindings.resolve(ref)
            if (nominal not in bindings.classes or bindings.type_parameters.get(nominal) or
                    not ref or any(c in ref[1] for c in ('!', '~', '?', '<', '[', chr(96)))):
                return None
            value = '@global::' + nominal.replace('+', '.')
        else:
            return None
        values.append(value)
    if list(signature) != values:
        return None
    result = ScalarArguments(values, [None] * len(values), ('!caller',))
    result.caller_generic_constraint = (0, 'class', False)
    result.caller_generic_forwarding = target
    return result


def explicit_open_caller_forwarding(invocation, method, raw, codec, bindings, owner, aliases):
    """Forward a complete declared parameter vector to a proved source receiver."""
    f = invocation.child_by_field_name('function')
    if (not f or f.type != 'member_access_expression' or invocation.has_error or method.has_error or
            method.type != 'method_declaration'):
        return None
    receiver, name = f.child_by_field_name('expression'), f.child_by_field_name('name')
    if not receiver or receiver.type not in ('identifier', 'member_access_expression') or not name or name.type != 'generic_name':
        return None
    reference = bindings.explicit_generic_instance_reference(receiver, method, owner, raw, codec, aliases or {})
    target = bindings.resolve(reference)
    if (target not in bindings.classes or bindings.type_parameters.get(target) or
            not reference or any(c in reference[1] for c in ('!', '~', '?', '<', '[', chr(96)))):
        return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'for_statement', 'foreach_statement', 'catch_clause', 'query_expression'):
            return None
        current = current.parent
    if current != method:
        return None
    generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    actuals = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
    slots = [p.child_by_field_name('name') for p in generic.named_children if p.type == 'type_parameter'] if generic else []
    actual = [c for c in actuals.named_children if c.type != 'comment'] if actuals else []
    if (len(slots) != 1 or not slots[0] or len(actual) != 1 or actual[0].type != 'identifier' or
            not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', text(slots[0], raw, codec)) or
            text(slots[0], raw, codec) != text(actual[0], raw, codec)):
        return None
    slot = text(slots[0], raw, codec)
    caller = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                              bindings=bindings, owner=owner, aliases=aliases, allow_constraints=True)
    if (not caller or caller.constraints != [(0, 'class', False)] or caller.params or any(caller.modes) or
            len(caller) < 2 or not any('#~0' in kind for kind in caller)):
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if len(rows) != len(caller) or any(row.type != 'argument' for row in rows):
        return None
    for row, parameter, kind in zip(rows, caller.names, caller):
        operands = [c for c in row.children if c.type != 'comment']
        if (len(operands) != 1 or operands[0].type != 'identifier' or
                text(operands[0], raw, codec).removeprefix('@') != parameter):
            return None
        operand = operands[0]
        if '#~0' in kind:
            if open_caller_parameter(operand, method, raw, codec, bindings, owner, aliases, slot) != kind:
                return None
        else:
            root = bindings.receiver(operand, method, owner, raw, codec, aliases or {})
            ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
            if kind in SCALAR_TYPES | {'object'}:
                if not ref or ref[1] != '#' + kind:
                    return None
            elif (not kind.startswith('@global::') or any(c in kind for c in ('!', '~', '?', '<', '[', chr(96))) or
                  not ref or bindings.resolve(ref) != bindings.resolve(('', kind[1:])) or
                  bindings.resolve(ref) not in bindings.classes):
                return None
    values = ScalarArguments(list(caller), [None] * len(caller), ('!caller',))
    values.caller_generic_constraint = caller.constraints[0]
    values.caller_generic_forwarding = target
    return values


def exact_open_caller_single_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """Prove one explicit caller-class slot and a closed/open nominal operand."""
    f = invocation.child_by_field_name('function')
    if not f or invocation.has_error or method.has_error or method.type != 'method_declaration':
        return None
    target = owner
    if f.type == 'member_access_expression':
        receiver = f.child_by_field_name('expression')
        member = f.child_by_field_name('name')
        if not member or member.type != 'generic_name' or not receiver or receiver.type not in ('identifier', 'member_access_expression'):
            return None
        ref = bindings.explicit_generic_instance_reference(receiver, method, owner, raw, codec, aliases or {})
        target = bindings.resolve(ref)
        if target not in bindings.classes or bindings.type_parameters.get(target):
            return None
        f = f.child_by_field_name('name')
    if not f or f.type != 'generic_name':
        return None
    generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    actuals = next((c for c in f.named_children if c.type == 'type_argument_list'), None)
    slots = [p.child_by_field_name('name') for p in generic.named_children if p.type == 'type_parameter'] if generic else []
    actual = [c for c in actuals.named_children if c.type != 'comment'] if actuals else []
    if (len(slots) != 1 or not slots[0] or len(actual) != 1 or actual[0].type != 'identifier' or
            not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', text(actual[0], raw, codec)) or
            text(slots[0], raw, codec) != text(actual[0], raw, codec)):
        return None
    slot = text(actual[0], raw, codec)
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'for_statement', 'foreach_statement', 'catch_clause', 'query_expression'):
            return None
        current = current.parent
    if current != method:
        return None
    caller = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                              bindings=bindings, owner=owner, aliases=aliases, allow_constraints=True)
    if caller is None or caller.constraints != [(0, 'class', False)]:
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if len(rows) != 1 or rows[0].type != 'argument':
        return None
    parts = [c for c in rows[0].children if c.type != 'comment']
    if len(parts) != 1 or not parts[0].is_named:
        return None
    operand = parts[0]
    value = None
    if operand.type == 'identifier':
        value = open_caller_parameter(operand, method, raw, codec, bindings, owner, aliases, slot)
        if not value:
            root = bindings.receiver(operand, method, owner, raw, codec, aliases or {})
            ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
            declared = bindings.resolve(ref)
            if declared in bindings.classes and not bindings.type_parameters.get(declared) and ref and not any(
                    c in ref[1] for c in ('!', '~', '?', '<', '[', chr(96))):
                value = '@global::' + declared.replace('+', '.')
    elif operand.type == 'invocation_expression':
        value = open_caller_nominal_result(operand, method, raw, codec, bindings, owner, aliases, slot)
    if not value or not (value.startswith('@global::') or open_caller_external_class_chain(value, bindings)):
        return None
    values = ScalarArguments([value], [None], ('!caller',))
    values.caller_generic_constraint = caller.constraints[0]
    values.caller_generic_owner = owner
    values.caller_generic_target = target
    return values


def explicit_out_vector_for_open_caller(invocation, method, raw, codec, bindings, owner, aliases):
    """Exact explicit out vector introduced by a direct preceding statement."""
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if len(rows) not in (2, 3) or any(row.type != 'argument' for row in rows):
        return None
    operands = [[c for c in row.children if c.type != 'comment'] for row in rows]
    if any(len(p) != 1 or p[0].type != 'identifier' for p in operands):
        return None
    array = operands[-1][0]
    entry = bindings.visible_out_declaration(array, method, raw, codec)
    if not entry or invocation.parent.type != 'return_statement':
        return None
    kind, declaration, producer, statement = entry
    if (kind.type != 'array_type' or statement.parent != invocation.parent.parent or
            statement.end_byte > invocation.start_byte or statement.has_error):
        return None
    # The producer is unconditionally evaluated in the same block. Do not
    # infer its method target, only its explicitly declared out-local type.
    if statement.type == 'expression_statement':
        if [c for c in statement.named_children if c.type != 'comment'] != [producer]:
            return None
    elif statement.type == 'local_declaration_statement':
        parent = producer.parent
        if not parent or parent.type != 'variable_declarator' or parent.parent.parent != statement:
            return None
        if len([c for c in parent.parent.named_children if c.type == 'variable_declarator']) != 1:
            return None
    else:
        return None
    name = text(array, raw, codec)
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name):
        return None
    pending, declarations = [method], []
    while pending:
        current = pending.pop()
        if current.type in ('parameter', 'variable_declarator', 'type_parameter', 'catch_declaration',
                            'declaration_expression', 'declaration_pattern', 'local_function_statement',
                            'foreach_statement', 'parameter_list'):
            if current.type != 'parameter_list' or any(c.type == 'params' for c in current.children):
                identifier = current.child_by_field_name('left' if current.type == 'foreach_statement' else 'name')
                if identifier and identifier.type == 'identifier':
                    spelling = text(identifier, raw, codec)
                    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', spelling):
                        return None
                    if spelling == name:
                        declarations.append(current)
        if current.type in ('query_expression', 'recursive_pattern', 'var_pattern', 'tuple_pattern', 'implicit_parameter'):
            return None
        pending.extend(current.named_children)
    if declarations != [declaration]:
        return None
    value = value_type(kind, raw, codec, bindings, owner, method, aliases)
    if (not value or not value.startswith('@external::') or not value.endswith('[]') or
            value[11:-2] in bindings.types or bindings.external_types.get(value[11:-2], (None,))[0] != 'class'):
        return None
    return array, value


def open_constructor_caller_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """Forward an explicit caller new()-slot with one exact nominal CLI operand."""
    from csharp_receiver_binding import local_names, anonymous_shadows, possible_shadows, static_scope
    function = invocation.child_by_field_name('function')
    if (not function or function.type != 'generic_name' or method.type != 'method_declaration' or
            invocation.has_error or method.has_error or owner not in bindings.classes or
            owner in bindings.base_types or owner in bindings.incomplete_type_bases or bindings.type_parameters.get(owner) or
            not static_scope(method, raw, codec) or bindings.static_imports(method)):
        return None
    name = next((c for c in function.named_children if c.type == 'identifier'), None)
    generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    actuals = next((c for c in function.named_children if c.type == 'type_argument_list'), None)
    slots = [p.child_by_field_name('name') for p in generic.named_children if p.type == 'type_parameter'] if generic else []
    actual = [c for c in actuals.named_children if c.type != 'comment'] if actuals else []
    if (not name or len(slots) != 1 or not slots[0] or len(actual) != 1 or actual[0].type != 'identifier' or
            not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', text(slots[0], raw, codec)) or
            text(slots[0], raw, codec) != text(actual[0], raw, codec)):
        return None
    spelling = text(name, raw, codec).removeprefix('@')
    lexical, scoped = local_names(method, raw, codec), anonymous_shadows(invocation, method, raw, codec)
    if (lexical is None or scoped is None or spelling in lexical or spelling in scoped or
            spelling in possible_shadows(method, raw, codec) or text(slots[0], raw, codec) in scoped):
        return None
    current, lambda_seen = invocation.parent, False
    while current and current != method:
        if current.type == 'lambda_expression':
            if (lambda_seen or current.has_error or current.child_by_field_name('body') != invocation or
                    any(c.type == 'modifier' for c in current.named_children)):
                return None
            parameters = current.child_by_field_name('parameters')
            if not parameters or parameters.type != 'implicit_parameter':
                return None
            lambda_seen = True
        elif current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression',
                             'for_statement', 'foreach_statement', 'using_statement', 'catch_clause'):
            return None
        current = current.parent
    if current != method:
        return None
    caller = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                              bindings=bindings, owner=owner, aliases=aliases, allow_constraints=True)
    if caller is None or caller.constraints != [(0, None, True)] or any(caller.modes) or caller.params:
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    operands = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
    if len(operands) != 1:
        return None
    operand = operands[0]
    root, member = operand, None
    if operand.type == 'member_access_expression':
        root, member = operand.child_by_field_name('expression'), operand.child_by_field_name('name')
        if not member or member.type != 'identifier':
            return None
    if not root or root.type != 'identifier':
        return None
    parameter = text(root, raw, codec).removeprefix('@')
    if parameter not in caller.names or parameter in scoped:
        return None
    declared = caller[caller.names.index(parameter)]
    if (not declared.startswith('@external::') or not bindings.exact_closed_nominal_slot(owner, declared[1:]) or
            bindings.external_types.get(declared[11:], (None,))[0] != 'class'):
        return None
    receiver = bindings.receiver(root, method, owner, raw, codec, aliases or {})
    reference = bindings.receiver_reference(receiver, owner) if receiver and receiver[0] == 'type' else None
    if not reference or reference[1] != declared[1:]:
        return None
    kind = bindings.external_member(reference, text(member, raw, codec).removeprefix('@')) if member else declared
    if (not kind or not kind.startswith('@external::') or not bindings.exact_closed_nominal_slot(owner, kind[1:]) or
            bindings.external_types.get(kind[11:], (None,))[0] != 'class'):
        return None
    group = bindings.generic_source_methods.get((owner, spelling), ())
    if len(group) != 1 or (owner, spelling) in bindings.members or (owner, spelling) in bindings.nested_names:
        return None
    arity, bounds, signature, _, _, static = group[0]
    if (arity != 1 or not static or not signature or signature.params or any(signature.modes) or
            any(c != caller.constraints[0] for c in signature.constraints) or list(signature) != [kind]):
        return None
    values = ScalarArguments([kind], [None], ('!caller',))
    values.caller_generic_constraint = caller.constraints[0]
    values.caller_generic_owner = owner
    return values


def unconstrained_explicit_lexical_slot_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """An unconstrained own generic static target with an exact lexical T slot."""
    from csharp_receiver_binding import local_names, anonymous_shadows, possible_shadows, static_scope
    function = invocation.child_by_field_name('function')
    if (not function or function.type != 'generic_name' or invocation.has_error or method.has_error or
            method.type != 'method_declaration' or owner not in bindings.classes or '+' in owner or
            owner in bindings.base_types or owner in bindings.incomplete_type_bases or
            not static_scope(method, raw, codec) or bindings.static_imports(method)):
        return None
    identifier = next((c for c in function.named_children if c.type == 'identifier'), None)
    generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    actuals = next((c for c in function.named_children if c.type == 'type_argument_list'), None)
    method_slots = [p.child_by_field_name('name') for p in generic.named_children if p.type == 'type_parameter'] if generic else []
    slots = [text(slot, raw, codec) for slot in method_slots if slot] if generic else list(bindings.type_parameters.get(owner, ()))
    actual = [c for c in actuals.named_children if c.type != 'comment'] if actuals else []
    if (not identifier or len(slots) != 1 or len(actual) != 1 or actual[0].type != 'identifier' or
            not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', slots[0]) or text(actual[0], raw, codec) != slots[0]):
        return None
    spelling = text(identifier, raw, codec).removeprefix('@')
    lexical, scoped = local_names(method, raw, codec), anonymous_shadows(invocation, method, raw, codec)
    if (lexical is None or scoped is None or spelling in lexical or spelling in scoped or
            spelling in possible_shadows(method, raw, codec) or slots[0] in scoped):
        return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'for_statement', 'foreach_statement', 'using_statement', 'catch_clause', 'query_expression'):
            return None
        current = current.parent
    if current != method:
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    operands = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
    if len(operands) != 1 or operands[0].type != 'identifier':
        return None
    operand = operands[0]
    parameter = text(operand, raw, codec).removeprefix('@')
    parameters = method.child_by_field_name('parameters')
    matches = [p for p in parameters.named_children if p.type == 'parameter' and (n := p.child_by_field_name('name')) and
               text(n, raw, codec).removeprefix('@') == parameter] if parameters else []
    if len(matches) != 1 or any(c.type == 'modifier' for c in matches[0].named_children):
        return None
    value = value_type(matches[0].child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)
    receiver = bindings.receiver(operand, method, owner, raw, codec, aliases or {})
    reference = bindings.receiver_reference(receiver, owner) if receiver and receiver[0] == 'type' else None
    if value not in SCALAR_TYPES | {'object'} or not reference or reference[1] != '#' + value:
        return None
    group = bindings.generic_source_methods.get((owner, spelling), ())
    if len(group) != 1 or (owner, spelling) in bindings.members or (owner, spelling) in bindings.nested_names:
        return None
    arity, bounds, signature, _, _, static = group[0]
    if (arity != 1 or not static or not signature or signature.constraints or signature.params or
            any(signature.modes) or list(signature) != [value]):
        return None
    result = ScalarArguments([value], [None], ('!caller',))
    result.caller_generic_constraint = (0, None, False)
    result.caller_generic_owner = owner
    return result


def declared_params_forwarding_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Normal-form forwarding of a declared external class params vector."""
    from csharp_receiver_binding import local_names, anonymous_shadows, possible_shadows
    function = invocation.child_by_field_name('function')
    if (not function or function.type not in ('identifier', 'generic_name') or
            invocation.has_error or method.has_error or method.type != 'method_declaration' or
            owner not in bindings.classes or owner in bindings.incomplete_type_bases):
        return None
    name = function if function.type == 'identifier' else next((c for c in function.named_children if c.type == 'identifier'), None)
    if not name:
        return None
    spelling = text(name, raw, codec).removeprefix('@')
    lexical, scoped = local_names(method, raw, codec), anonymous_shadows(invocation, method, raw, codec)
    if (lexical is None or scoped is None or spelling in lexical or spelling in scoped or
            spelling in possible_shadows(method, raw, codec) or bindings.static_imports(method)):
        return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'for_statement', 'foreach_statement', 'using_statement', 'catch_clause', 'query_expression'):
            return None
        current = current.parent
    if current != method:
        return None
    caller = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                              bindings=bindings, owner=owner, aliases=aliases, allow_constraints=True)
    if (not caller or not caller.params or any(caller.modes) or len(caller) != 2 or caller[0] != 'string' or
            not caller[1].startswith('@external::') or not caller[1].endswith('[]') or
            not bindings.exact_pair_slot(owner, caller[1][1:-2]) or
            bindings.external_types.get(caller[1][11:-2], (None,))[0] != 'class'):
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    operands = [[c for c in row.children if c.type != 'comment'] for row in rows if row.type == 'argument']
    if len(rows) != len(operands) or len(rows) not in (2, 3) or any(len(parts) != 1 for parts in operands):
        return None
    for parts, parameter, kind in zip(operands[-2:], caller.names, caller):
        operand = parts[0]
        if operand.type != 'identifier' or text(operand, raw, codec).removeprefix('@') != parameter:
            return None
        receiver = bindings.receiver(operand, method, owner, raw, codec, aliases or {})
        reference = bindings.receiver_reference(receiver, owner) if receiver and receiver[0] == 'type' else None
        if not reference or reference[1] != ('#string' if kind == 'string' else kind[1:]):
            return None
    if function.type == 'identifier':
        return ScalarArguments(list(caller), [None, None]) if len(rows) == 2 else None
    generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    actuals = next((c for c in function.named_children if c.type == 'type_argument_list'), None)
    slots = [p.child_by_field_name('name') for p in generic.named_children if p.type == 'type_parameter'] if generic else []
    actual = [c for c in actuals.named_children if c.type != 'comment'] if actuals else []
    if (caller.constraints != [(0, 'class', False)] or len(slots) != 1 or not slots[0] or len(actual) != 1 or
            actual[0].type != 'identifier' or text(actual[0], raw, codec) != text(slots[0], raw, codec) or
            not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', text(slots[0], raw, codec)) or
            len(rows) != 3 or operands[0][0].type != 'element_access_expression'):
        return None
    result = bindings.source_indexer_result_reference(operands[0][0], method, owner, raw, codec, aliases or {})
    target = bindings.resolve(result)
    if (target not in bindings.classes or bindings.type_parameters.get(target) or chr(96) in target or
            not result or any(c in result[1] for c in ('!', '~', '?', '<', '[', chr(96)))):
        return None
    values = ScalarArguments(['@global::' + target.replace('+', '.'), *caller], [None, None, None], ('!caller',))
    values.caller_generic_constraint = caller.constraints[0]
    values.caller_generic_owner = owner
    values.caller_generic_array = True
    return values



def open_caller_generic_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Bind an explicit single caller slot without pretending it is a concrete type."""
    function = invocation.child_by_field_name('function')
    if (not function or function.type != 'generic_name' or method.type != 'method_declaration' or
            invocation.has_error or method.has_error):
        return None
    generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    actuals = next((c for c in function.named_children if c.type == 'type_argument_list'), None)
    slots = [p.child_by_field_name('name') for p in generic.named_children if p.type == 'type_parameter'] if generic else []
    actual = [c for c in actuals.named_children if c.type != 'comment'] if actuals else []
    if (len(slots) != 1 or not slots[0] or len(actual) != 1 or actual[0].type != 'identifier' or
            text(slots[0], raw, codec).removeprefix('@') != text(actual[0], raw, codec).removeprefix('@')):
        return None
    # Restrict the new proof to the ordinary lexical body or an evaluated
    # using resource. A captured/open slot in nested scopes needs more proof.
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'for_statement', 'foreach_statement', 'catch_clause', 'query_expression'):
            return None
        current = current.parent
    if current != method:
        return None
    caller = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                              bindings=bindings, owner=owner, aliases=aliases, allow_constraints=True)
    if caller is None or len(caller.constraints) != 1:
        return None
    index, base, constructor = caller.constraints[0]
    if (index != 0 or constructor or not base or base != 'class' and not (
            base.startswith('@global::') and not any(c in base for c in ('!', '~', '?', '<', chr(96))) and
            bindings.resolve(('', base[1:])) in bindings.classes)):
        return None

    vector = (explicit_out_vector_for_open_caller(invocation, method, raw, codec, bindings, owner, aliases)
              if base == 'class' and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', text(actual[0], raw, codec)) else None)

    def declared_operand(node):
        if node.type != 'identifier':
            return None
        if vector and node == vector[0]:
            return vector[1]
        root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
        ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not ref:
            return None
        spelling = ref[1]
        if spelling.startswith('#') and spelling[1:] in SCALAR_TYPES | {'object'}:
            return spelling[1:]
        if spelling.startswith('external::') and bindings.external_types.get(spelling[10:], (None,))[0] == 'class':
            return '@' + spelling
        target = bindings.resolve(ref)
        if (target in bindings.classes and not bindings.type_parameters.get(target) and
                not any(c in spelling for c in ('!', '~', '?', '<'))):
            return '@global::' + target.replace('+', '.')
        return None

    values = positional_literal_arguments(invocation, raw, codec, scoped_value=declared_operand,
                                           type_arguments=('!caller',))
    if vector:
        if not values or values[-1] != vector[1] or not (len(values) == 2 and values[0] == 'string' or
                len(values) == 3 and values[1] == 'string' and values[0].startswith('@global::') and
                not any(c in values[0] for c in ('!', '~', '?', '<', '[', chr(96)))):
            return None
        values.caller_generic_array = True
    elif (not values or any(value == 'null' or any(c in value for c in ('!', '~', '?', '<', '['))
                            for value in values) or not any(value.startswith('@') for value in values)):
        return None
    values.caller_generic_constraint = caller.constraints[0]
    values.caller_generic_owner = owner
    return values


def inferred_class_slot_signature(signature):
    return (isinstance(signature, ScalarSignature) and signature.generic_arity == 1 and
            list(signature) == ['~0'] and not signature.constraints and not signature.params and
            not any(signature.modes) and not any(signature.optional))


def inferred_class_slot_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """A class slot can supply a distinct inferred unconstrained method slot."""
    from csharp_receiver_binding import local_names, static_scope
    slots = bindings.type_parameters.get(owner, ())
    function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
    if (owner not in bindings.classes or '+' in owner or len(slots) != 1 or
            not function or function.type != 'identifier' or not arguments or
            invocation.type != 'invocation_expression' or invocation.has_error or method.has_error or
            method.type not in ('method_declaration', 'property_declaration') or
            any(c.type == 'type_parameter_list' for c in method.named_children) or
            static_scope(method, raw, codec) or bindings.static_imports(method)):
        return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'query_expression', 'labeled_statement'):
            return None
        current = current.parent
    if current != method:
        return None
    rows = [c for c in arguments.named_children if c.type != 'comment']
    if len(rows) != 1 or rows[0].type != 'argument':
        return None
    parts = [c for c in rows[0].children if c.type != 'comment']
    if len(parts) != 1 or parts[0].type != 'identifier':
        return None
    operand = parts[0]
    spelling = text(operand, raw, codec).removeprefix('@')
    name = text(function, raw, codec).removeprefix('@')
    shadows = local_names(method, raw, codec)
    if shadows is None or name in shadows:
        return None
    group = bindings.generic_source_methods.get((owner, name), ())
    if len(group) != 1 or len(bindings.nominal_result_methods.get((owner, name), ())) != 1:
        return None
    arity, bounds, signature, _, public, static = group[0]
    if (arity != 1 or bounds != (1, 1) or not public or static or
            not inferred_class_slot_signature(signature)):
        return None
    # A generic source base may end at a known interface-only declaration.
    # Do not interpret that interface as a source class or guess an unknown
    # base; the ordinary method-owner pass still proves the unique group.
    current, seen = owner, set()
    while current:
        if current in seen or current not in bindings.classes or current in bindings.incomplete_type_bases:
            return None
        seen.add(current)
        key = current, name
        if current != owner and (key in bindings.nominal_result_methods or key in bindings.generic_source_methods or
                                 key in bindings.scalar_members or key in bindings.nested_names):
            return None
        if current not in bindings.base_types:
            break
        base = bindings.bases.get(current)
        parent = bindings.resolve(base, base=True)
        if bindings.kinds.get(parent) == 'interface':
            break
        if not parent:
            if (base and base[1].startswith('external::') and
                    bindings.external_types.get(base[1][10:], (None,))[0] == 'interface' and
                    bindings.external_extension_safe(base, name)):
                break
            return None
        current = parent
    slot = '!' + slots[0]
    expected = owner, slot
    pattern = bindings.positive_pattern_kind(operand, method, raw, codec)
    if pattern:
        reference = bindings.reference(pattern, owner, method, raw, codec, aliases or {})
    else:
        # Only an exact own instance declaration, with the existing lexical
        # member proof. Never infer from a generic-looking field spelling.
        if (spelling in shadows or bindings.receiver(operand, method, owner, raw, codec, aliases or {}) or
                not bindings.implicit_member(operand, method, owner, raw, codec, shadows)):
            return None
        member = bindings.scalar_members.get((owner, spelling))
        # Open class slots are retained as symbolic scalar-member evidence,
        # not as resolvable receiver references.
        if not member or member[:3] != (slot, False, True):
            return None
        reference = expected
    if reference != expected:
        return None
    result = ScalarArguments([slot], [None])
    result.inferred_class_slot_owner = owner
    return result


def own_params_capture_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """An unchanged static object[] type, even inside a lexical callback."""
    from csharp_receiver_binding import local_names, anonymous_shadows
    if (invocation.has_error or method.has_error or method.type != 'method_declaration' or
            owner not in bindings.classes or bindings.type_parameters.get(owner)):
        return None
    parameters, body = method.child_by_field_name('parameters'), method.child_by_field_name('body')
    if not parameters or not body:
        return None
    # The grammar emits either a parameter with a params modifier or a
    # final direct params declaration on the parameter list itself.
    direct = any(c.type == 'params' for c in parameters.children)
    kind = parameters.child_by_field_name('type') if direct else None
    name = parameters.child_by_field_name('name') if direct else None
    if not direct:
        rows = [c for c in parameters.named_children if c.type == 'parameter']
        param = rows[-1] if rows else None
        if param and any(c.type == 'modifier' and text(c, raw, codec) == 'params' for c in param.named_children):
            kind, name = param.child_by_field_name('type'), param.child_by_field_name('name')
    if not name or not kind or value_type(kind, raw, codec, bindings, owner, method, aliases) != 'object[]':
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    parts = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
    if len(parts) != 1 or parts[0].type != 'identifier':
        return None
    operand = parts[0]
    spelling = text(name, raw, codec).removeprefix('@')
    if text(operand, raw, codec).removeprefix('@') != spelling:
        return None
    shadows, scoped = local_names(body, raw, codec), anonymous_shadows(operand, method, raw, codec)
    if shadows is None or scoped is None or spelling in shadows or spelling in scoped:
        return None
    current = operand.parent
    while current and current != method:
        if current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression', 'labeled_statement'):
            return None
        if current.type == 'lambda_expression' and any(
                c.type == 'modifier' and text(c, raw, codec) == 'static' for c in current.named_children):
            return None
        current = current.parent
    if current != method:
        return None
    values = ScalarArguments(['object[]'], [None])
    values.own_params_capture = True
    return values


def own_open_pair_slot_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """Exact open CLI pair getter on a declared parameter in an own overload group."""
    from csharp_receiver_binding import local_names, static_scope, generic_parts
    function = invocation.child_by_field_name('function')
    body = method.child_by_field_name('body')
    if (not function or function.type != 'identifier' or invocation.has_error or method.has_error or
            method.type != 'method_declaration' or not body or body.type != 'arrow_expression_clause' or
            owner not in bindings.classes or static_scope(method, raw, codec) or
            any(c.type == 'type_parameter_list' for c in method.named_children)):
        return None
    name = text(function, raw, codec).removeprefix('@')
    shadows = local_names(method, raw, codec)
    if shadows is None or name in shadows or bindings.static_imports(method):
        return None
    current = invocation.parent
    while current and current != body:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'query_expression'):
            return None
        current = current.parent
    if current != body:
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    operands = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
    if len(operands) != 1 or operands[0].type != 'member_access_expression':
        return None
    root, member = operands[0].child_by_field_name('expression'), operands[0].child_by_field_name('name')
    if not root or root.type != 'identifier' or not member or member.type != 'identifier':
        return None
    spelling = text(root, raw, codec).removeprefix('@')
    parameters = method.child_by_field_name('parameters')
    matches = [p for p in parameters.named_children if p.type == 'parameter' and (n := p.child_by_field_name('name')) and
               text(n, raw, codec).removeprefix('@') == spelling] if parameters else []
    if len(matches) != 1 or any(c.type == 'modifier' for c in matches[0].named_children):
        return None
    pair = open_class_pair_type(matches[0].child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)
    parts = generic_parts(pair) if pair else None
    if not parts:
        return None
    member_name = text(member, raw, codec).removeprefix('@')
    info = bindings.external_types.get(parts[0][11:])
    position = info[8].get(member_name) if info and len(info) > 8 and member_name in info[2] else None
    if member_name not in ('Key', 'Value') or type(position) is not int or position not in (0, 1):
        return None
    value = parts[1][position]
    group = bindings.callback_parameter_groups.get((owner, name), ())
    if (len(group) != 2 or any(bounds != (1, 1) or not signature or signature[1]
                               for bounds, signature in group) or
            {signature[0] for _, signature in group} != {(value,), (pair,)}):
        return None
    result = ScalarArguments([value], [None])
    result.own_open_pair_slot_identity = owner, pair
    return result


def own_class_slot_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """One direct caller class slot or its exact constrained interface getter."""
    from csharp_receiver_binding import local_names, static_scope
    slots = bindings.type_parameters.get(owner, ())
    function = invocation.child_by_field_name('function')
    if (not slots or owner not in bindings.classes or '+' in owner or
            invocation.type != 'invocation_expression' or invocation.has_error or method.has_error or
            method.type != 'method_declaration' or static_scope(method, raw, codec) or
            any(c.type == 'type_parameter_list' for c in method.named_children) or not function):
        return None
    if function.type == 'member_access_expression':
        receiver = function.child_by_field_name('expression')
        function = function.child_by_field_name('name')
        if not receiver or receiver.type != 'this' or not function:
            return None
    if function.type != 'identifier':
        return None
    name = text(function, raw, codec).removeprefix('@')
    shadows = local_names(method, raw, codec)
    if shadows is None or name in shadows or bindings.static_imports(method):
        return None
    group = bindings.callback_parameter_groups.get((owner, name), ())
    if len(group) != 1 or group[0][0] != (1, 1) or not group[0][1] or group[0][1][1]:
        return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'query_expression', 'labeled_statement'):
            return None
        current = current.parent
    if current != method:
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    parts = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
    if len(parts) != 1:
        return None
    operand = parts[0]
    member = None
    if operand.type == 'member_access_expression':
        member = operand.child_by_field_name('name')
        operand = operand.child_by_field_name('expression')
    if not operand or operand.type != 'identifier':
        return None
    root = bindings.receiver(operand, method, owner, raw, codec, aliases or {})
    if not root or root[0] != 'type' or root[1][0] != owner or root[1][1] not in {'!' + slot for slot in slots}:
        return None
    value = root[1][1]
    if member:
        interface = bindings.constrained_interface_member_receiver(root, owner)
        if not interface or member.type != 'identifier':
            return None
        value = bindings.scalar_member(interface, text(member, raw, codec).removeprefix('@'), owner, False)
        if value not in SCALAR_TYPES | {'object'}:
            return None
    if tuple(group[0][1][0]) != (value,):
        return None
    result = ScalarArguments([value], [None])
    result.own_class_slot_identity = owner
    return result


def exact_captured_source_alias_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """One implicit alias of a proved closed source value captured in an ordinary lambda."""
    from csharp_receiver_binding import anonymous_shadows, local_names
    if (not bindings or owner not in bindings.classes or method.type != 'method_declaration' or
            method.has_error or invocation.has_error or bindings.global_var_alias or
            'var' in bindings.simple_type_names or any('var' in scope for scope in (aliases or {}).values())):
        return None
    function = invocation.child_by_field_name('function')
    arguments = invocation.child_by_field_name('arguments')
    rows = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
    if not function or function.type != 'identifier' or len(rows) != 1 or rows[0].type != 'argument':
        return None
    operands = [c for c in rows[0].children if c.type != 'comment']
    if len(operands) != 1 or operands[0].type != 'identifier':
        return None
    operand = operands[0]
    name, spelling = text(function, raw, codec).removeprefix('@'), text(operand, raw, codec).removeprefix('@')
    body = method.child_by_field_name('body')
    if not body or body.type != 'block':
        return None
    current, lambda_ = invocation.parent, None
    while current and current != method:
        if current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression',
                            'switch_statement', 'for_statement', 'foreach_statement', 'using_statement',
                            'catch_clause', 'labeled_statement'):
            return None
        if current.type == 'lambda_expression':
            if lambda_ is not None or any(c.type == 'modifier' and text(c, raw, codec) == 'static'
                                         for c in current.named_children):
                return None
            lambda_ = current
        elif lambda_ is not None and current.type == 'block' and current != body:
            return None
        current = current.parent
    if current != method or lambda_ is None:
        return None
    class_body = method.parent
    own_group = [node for node in class_body.named_children if node.type == 'method_declaration' and
                 (n := node.child_by_field_name('name')) and text(n, raw, codec).removeprefix('@') == name]
    names = local_names(body, raw, codec)
    if not own_group or names is None or name in names:
        return None
    shadows = anonymous_shadows(operand, method, raw, codec)
    call_shadows = anonymous_shadows(function, method, raw, codec)
    entry = bindings.local_declarations(body, raw, codec).get(spelling)
    if shadows is None or spelling in shadows or call_shadows is None or name in call_shadows or not entry:
        return None
    statement, declaration, variables, variable = entry
    kind, var_name = declaration.child_by_field_name('type'), variable.child_by_field_name('name')
    initializer = [c for c in variable.named_children if c != var_name and c.type != 'comment']
    if (statement.end_byte > lambda_.start_byte or len(variables) != 1 or not kind or kind.type != 'implicit_type' or
            len(initializer) != 1 or initializer[0].type != 'identifier' or
            any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children)):
        return None
    root = bindings.receiver(initializer[0], method, owner, raw, codec, aliases or {})
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not reference:
        value = bindings.linq_source_member_value(initializer[0], method, owner, raw, codec, aliases or {})
        reference = (owner, value[1:]) if value and value.startswith('@global::') else None
    target = bindings.resolve(reference) if reference else None
    if target not in bindings.classes or chr(96) in target or not reference or any(c in reference[1] for c in ('<', '!', '~', '?', '[')):
        return None
    result = ScalarArguments(['@global::' + target.replace('+', '.')], [None])
    result.captured_source_alias = owner
    return result


def single_nominal_source_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """One statically exact closed CLR class operand for a source overload group."""
    from csharp_receiver_binding import local_names, anonymous_shadows, static_scope
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    parts = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
    if (len(parts) != 1 or parts[0].type not in ('identifier', 'member_access_expression', 'invocation_expression') or
            invocation.has_error or method.has_error or method.type not in ('method_declaration','property_declaration')):
        return None
    operand = parts[0]
    def exact_class(value):
        return (value and value.startswith('@external::') and not any(c in value for c in ('<','!', '~','?','[',chr(96))) and
                value[11:] not in bindings.types and bindings.external_types.get(value[11:], (None,))[0] == 'class')
    current, callback = operand.parent, False
    while current and current != method:
        if current.type in ('anonymous_method_expression','local_function_statement','query_expression'):
            return None
        if current.type == 'lambda_expression':
            if callback or any(c.type == 'modifier' and text(c, raw, codec) == 'static' for c in current.named_children):
                return None
            if (operand.type != 'identifier' and current.id not in bindings.contextual_parameters and
                    current.id not in bindings.contextual_event_parameters):
                return None
            callback = current
        current = current.parent
    if current != method:
        return None
    if operand.type == 'invocation_expression':
        function = operand.child_by_field_name('function')
        if (not function or function.type != 'identifier' or callback or static_scope(method, raw, codec) or
                owner not in bindings.classes or owner in bindings.base_types or
                owner in bindings.incomplete_type_bases or bindings.type_parameters.get(owner)):
            return None
        name = text(function, raw, codec).removeprefix('@')
        names, scoped = local_names(method, raw, codec), anonymous_shadows(function, method, raw, codec)
        key = owner, name
        group = bindings.own_external_nominal_returns.get(key, ())
        if (names is None or scoped is None or name in names or name in scoped or bindings.static_imports(method) or
                bindings.scalar_members.get(key) is not None or key in bindings.members or key in bindings.nested_names or
                len(group) != 1 or len(bindings.nominal_result_methods.get(key, ())) != 1):
            return None
        signature, value = group[0]
        inner_args = operand.child_by_field_name('arguments')
        inner_rows = [c for c in inner_args.named_children if c.type != 'comment'] if inner_args else []
        if not inner_args or any(c.type != 'argument' or len([p for p in c.children if p.type != 'comment']) != 1 or
                                c.named_children[0].type != 'identifier' for c in inner_rows):
            return None
        values = scalar_arguments(operand, method, raw, codec, bindings, owner, aliases)
        if (values is None or any(getattr(values,'names',())) or any(getattr(values,'modes',())) or
                getattr(values,'type_arguments',()) or len(values) != len(signature)):
            return None
        for actual, formal in zip(values, signature):
            if actual == formal:
                continue
            # Only a normal source-class upcast to a known CLI class;
            # no user-defined or target-typed conversions can select it.
            if (not actual.startswith('@global::') or not exact_class(formal) or
                    not bindings.conversion_safe([actual,formal])):
                return None
            if bindings.implicit_conversion(actual,formal):
                continue
            # A private nested source class is visible to its declaring
            # caller, not an arbitrary project-global lookup. Preserve the
            # exact lexical declaration already supplied by scalar_arguments
            # and require its direct, non-generic CLR class base. Do not
            # broaden general conversion visibility or admit unrelated types.
            target = bindings.resolve((owner, actual[1:]))
            if (not target or target.rpartition('+')[0] != owner or target not in bindings.classes or
                    target in bindings.incomplete_type_bases or target in bindings.user_conversions or
                    bindings.type_parameters.get(target) or any(c in actual for c in ('<', '!', '~', '?', '['))):
                return None
            base = bindings.bases.get(target)
            if (not base or not exact_class('@' + base[1]) or
                    not bindings.implicit_conversion('@' + base[1], formal)):
                return None
    elif callback and operand.type == 'identifier':
        # A captured var with an exact own static parameterless source
        # factory has the factory's declared compile-time type. Require
        # the single unshadowed factory group and the local's preceding
        # direct declaration in an ancestor block of this callback.
        from csharp_receiver_binding import local_scope_ranges
        spelling = text(operand, raw, codec).removeprefix('@')
        function = invocation.child_by_field_name('function')
        receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        receiver_root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {}) if receiver and receiver.type == 'identifier' else None
        receiver_ref = bindings.receiver_reference(receiver_root, owner) if receiver_root and receiver_root[0] == 'type' else None
        if (receiver_ref and bindings.resolve(receiver_ref) == owner and owner in bindings.classes and
                not bindings.type_parameters.get(owner) and owner not in bindings.incomplete_type_bases):
            current = callback.parent
            while current and current != method:
                if current.type in ('local_function_statement', 'query_expression', 'switch_statement', 'for_statement',
                                    'foreach_statement', 'using_statement', 'catch_clause'):
                    break
                if current.type == 'block' and (captured := bindings.local_declarations(current, raw, codec).get(spelling)):
                    statement, declaration, variables, variable = captured
                    kind = declaration.child_by_field_name('type')
                    name_node = variable.child_by_field_name('name')
                    initializer = [c for c in variable.named_children if c != name_node and c.type != 'comment']
                    ranges = local_scope_ranges(method, raw, codec)
                    shadows = anonymous_shadows(operand, method, raw, codec)
                    if (kind and kind.type == 'implicit_type' and statement.end_byte <= callback.start_byte and
                            len(variables) == 1 and len(initializer) == 1 and initializer[0].type == 'invocation_expression' and
                            ranges and ranges.get(spelling) == ((current.start_byte, current.end_byte),) and
                            shadows is not None and spelling not in shadows and
                            all(c.type in ('variable_declaration',';', 'comment') for c in statement.children)):
                        called = initializer[0].child_by_field_name('function')
                        arglist = initializer[0].child_by_field_name('arguments')
                        if called and called.type == 'identifier' and arglist and not any(c.type != 'comment' for c in arglist.named_children):
                            factory = text(called, raw, codec).removeprefix('@')
                            key = owner, factory
                            entry = bindings.method_returns.get(key)
                            names = local_names(method, raw, codec)
                            if (entry and names is not None and factory not in names and not bindings.static_imports(method) and
                                    bindings.scalar_members.get(key) is None and key not in bindings.members and key not in bindings.nested_names and
                                    entry[1] and entry[2] == (0, 0) and exact_class('@' + entry[0][1])):
                                values = ScalarArguments(['@' + entry[0][1]], [None])
                                values.exact_nominal_fallback = True
                                return values
                    break
                current = current.parent
        # Ordinary declared local capture is independent of the delegate's
        # contextual parameter. Require one preceding initialized method
        # body declaration, and the same lexical static type at this use.
        spelling = text(operand, raw, codec).removeprefix('@')
        body = method.child_by_field_name('body')
        shadows = anonymous_shadows(operand, method, raw, codec)
        entry = bindings.local_declarations(body, raw, codec).get(spelling) if body and body.type == 'block' else None
        if not entry or shadows is None or spelling in shadows:
            return None
        statement, declaration, variables, variable = entry
        kind = declaration.child_by_field_name('type')
        var_name = variable.child_by_field_name('name')
        if (statement.end_byte > callback.start_byte or len(variables) != 1 or not kind or
                kind.type == 'implicit_type' or
                not any(p != var_name and p.type != 'comment' for p in variable.named_children) or
                any(p.type not in ('variable_declaration',';', 'comment') for p in statement.children)):
            return None
        value = value_type(kind, raw, codec, bindings, owner, method, aliases)
        reference = bindings.external_expression_reference(operand, method, owner, raw, codec, aliases or {})
        if not value or not reference or value != '@' + reference[1]:
            return None
    else:
        ref = bindings.external_expression_reference(operand, method, owner, raw, codec, aliases or {})
        value = '@' + ref[1] if ref and ref[1].startswith('external::') else None
        if not value:
            value = bindings.linq_source_member_value(operand, method, owner, raw, codec, aliases or {})
    if not exact_class(value):
        return None
    values = ScalarArguments([value],[None])
    values.exact_nominal_fallback = True
    return values


def switch_ref_field_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Direct switch case, explicit initialized local and mutable source fields passed by ref."""
    from csharp_receiver_binding import local_names, static_scope
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if len(rows) < 2 or not all(c.type == 'argument' and any(p.type == 'ref' for p in c.children) for c in rows):
        return None
    if (method.type != 'method_declaration' or method.has_error or invocation.has_error or
            static_scope(method, raw, codec) or owner not in bindings.classes):
        return None
    statement = invocation.parent
    scope = statement.parent if statement and statement.type == 'expression_statement' else None
    if not scope or scope.type != 'switch_section' or scope.has_error:
        return None
    current = scope.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'query_expression', 'switch_section'):
            return None
        current = current.parent
    if current != method:
        return None
    function = invocation.child_by_field_name('function')
    instance = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
    if not instance or instance.type != 'identifier':
        return None
    root = bindings.receiver(instance, method, owner, raw, codec, aliases or {})
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    target = bindings.resolve(reference) if reference else None
    if target not in bindings.classes or bindings.type_parameters.get(target):
        return None
    names = local_names(method, raw, codec)
    if names is None:
        return None
    values, found_local, found_field = [], False, False
    for row in rows:
        children = [c for c in row.children if c.type != 'comment']
        if len(children) != 2 or children[0].type != 'ref' or children[1].type != 'identifier':
            return None
        operand = children[1]
        spelling = text(operand, raw, codec).removeprefix('@')
        entry = bindings.local_declarations(scope, raw, codec).get(spelling)
        if entry:
            decl_stmt, declaration, variables, variable = entry
            kind = declaration.child_by_field_name('type')
            n = variable.child_by_field_name('name')
            if (decl_stmt.end_byte > statement.start_byte or len(variables) != 1 or not kind or
                    kind.type == 'implicit_type' or
                    any(c.type not in ('variable_declaration',';', 'comment') for c in decl_stmt.children) or
                    not any(c != n and c.type != 'comment' for c in variable.named_children)):
                return None
            value = value_type(kind, raw, codec, bindings, owner, method, aliases)
            if value not in SCALAR_TYPES | {'object'}:
                return None
            found_local = True
        else:
            if spelling in names:
                return None
            declaring, seen, value = owner, set(), None
            while declaring in bindings.classes and declaring not in seen:
                seen.add(declaring)
                key = declaring, spelling
                if key in bindings.scalar_members:
                    field = bindings.mutable_instance_fields.get(key)
                    if not field or declaring != owner and not field[1]:
                        return None
                    candidate = field[0]
                    if candidate in SCALAR_TYPES | {'object'}:
                        value = candidate
                    elif (candidate.startswith('@external::') and candidate[11:] not in bindings.types and
                          bindings.external_types.get(candidate[11:], (None,))[0] == 'struct'):
                        value = candidate
                    break
                if (key in bindings.method_returns or key in bindings.nested_names or key in bindings.static_member_types or
                        declaring in bindings.incomplete_type_bases or bindings.type_parameters.get(declaring)):
                    return None
                declaring = bindings.resolve(bindings.bases.get(declaring), base=True)
            if value is None:
                return None
            found_field = True
        values.append(value)
    if not found_local or not found_field:
        return None
    result = ScalarArguments(values, [None] * len(values), [], ['ref'] * len(values))
    result.switch_ref_fields = True
    return result


def own_fixed_capture_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Identity types of ordinary captured locals/parameters in one lexical lambda."""
    from csharp_receiver_binding import anonymous_shadows, local_names
    if (method.type != 'method_declaration' or method.has_error or invocation.has_error or
            owner not in bindings.classes or bindings.type_parameters.get(owner)):
        return None
    function = invocation.child_by_field_name('function')
    receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
    name = function.child_by_field_name('name') if receiver else None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if not receiver or not name or name.type != 'identifier' or not rows:
        return None
    operands = []
    for row in rows:
        children = [c for c in row.children if c.type != 'comment']
        if row.type != 'argument' or len(children) != 1 or children[0].type != 'identifier':
            return None
        operands.append(children[0])
    body = method.child_by_field_name('body')
    if not body or body.type != 'block':
        return None
    current, lambda_ = invocation.parent, None
    while current and current != method:
        if current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression',
                            'switch_statement', 'for_statement', 'foreach_statement', 'using_statement',
                            'catch_clause', 'labeled_statement'):
            return None
        if current.type == 'lambda_expression':
            if lambda_ is not None or any(c.type == 'modifier' and text(c, raw, codec) == 'static'
                                         for c in current.named_children):
                return None
            lambda_ = current
        elif lambda_ is not None and current.type == 'block' and current != body:
            return None
        current = current.parent
    if current != method or lambda_ is None:
        return None
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
    ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not ref or bindings.resolve(ref) != owner:
        return None
    params = method.child_by_field_name('parameters')
    parameter_rows = [c for c in params.named_children if c.type == 'parameter'] if params else []
    locals_ = bindings.local_declarations(body, raw, codec)
    names = local_names(body, raw, codec)
    if names is None:
        return None
    values = []
    for operand in operands:
        spelling = text(operand, raw, codec).removeprefix('@')
        scoped = anonymous_shadows(operand, method, raw, codec)
        if scoped is None or spelling in scoped:
            return None
        if spelling in locals_:
            statement, declaration, variables, variable = locals_[spelling]
            kind = declaration.child_by_field_name('type')
            var_name = variable.child_by_field_name('name')
            if (statement.end_byte > lambda_.start_byte or len(variables) != 1 or
                    not kind or kind.type == 'implicit_type' or
                    len([c for c in variable.named_children if c != var_name and c.type != 'comment']) != 1 or
                    any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children)):
                return None
        else:
            if spelling in names:
                return None
            matching = [p for p in parameter_rows if (n := p.child_by_field_name('name')) and
                        text(n, raw, codec).removeprefix('@') == spelling]
            if len(matching) != 1 or any(c.type == 'modifier' for c in matching[0].named_children):
                return None
            kind = matching[0].child_by_field_name('type')
        value = value_type(kind, raw, codec, bindings, owner, method, aliases)
        if not value:
            return None
        values.append(value)
    result = ScalarArguments(values, [None] * len(values))
    result.own_fixed_capture = True
    return result


def captured_local_source_ref_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Two explicit captured locals in one ordinary lambda, one passed by ref."""
    args = invocation.child_by_field_name('arguments')
    if not args or not any(c.type == 'ref' for row in args.named_children for c in row.children):
        return None
    if method.type != 'method_declaration' or method.has_error or invocation.has_error:
        return None
    function = invocation.child_by_field_name('function')
    receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
    name = function.child_by_field_name('name') if receiver else None
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if (not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier' or
            len(rows) != 2):
        return None
    operands, modes = [], []
    for row in rows:
        if row.type != 'argument' or row.child_by_field_name('name'):
            return None
        children = [c for c in row.children if c.type != 'comment']
        mode = 'ref' if len(children) == 2 and children[0].type == 'ref' else ''
        if len(children) != (2 if mode else 1) or children[-1].type != 'identifier':
            return None
        operands.append(children[-1])
        modes.append(mode)
    if modes.count('ref') != 1:
        return None
    # The actual call is a direct statement in a parameterless nonstatic
    # lambda body. No method/parameter ref captures or nested scopes.
    statement = invocation.parent
    body = statement.parent if statement and statement.type == 'expression_statement' else None
    lambda_ = body.parent if body and body.type == 'block' else None
    if (not lambda_ or lambda_.type != 'lambda_expression' or lambda_.child_by_field_name('body') != body or
            lambda_.has_error or any(c.type == 'modifier' and text(c, raw, codec) == 'static' for c in lambda_.named_children)):
        return None
    parameters = lambda_.child_by_field_name('parameters')
    if not parameters or parameters.type != 'parameter_list' or parameters.named_children:
        return None
    scope = lambda_.parent
    while scope and scope != method and scope.type not in ('block', 'switch_section'):
        if scope.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                          'query_expression', 'for_statement', 'foreach_statement', 'using_statement', 'catch_clause'):
            return None
        scope = scope.parent
    if not scope or scope.type not in ('block', 'switch_section') or scope.has_error:
        return None
    from csharp_receiver_binding import anonymous_shadows
    values = []
    for operand, mode in zip(operands, modes):
        spelling = text(operand, raw, codec).removeprefix('@')
        shadows = anonymous_shadows(operand, method, raw, codec)
        entry = bindings.local_declarations(scope, raw, codec).get(spelling)
        if shadows is None or spelling in shadows or not entry:
            return None
        statement, declaration, variables, variable = entry
        kind = declaration.child_by_field_name('type')
        var_name = variable.child_by_field_name('name')
        initializer = [c for c in variable.named_children if c != var_name and c.type != 'comment']
        if (statement.end_byte > lambda_.start_byte or statement.has_error or len(variables) != 1 or
                not kind or kind.type == 'implicit_type' or len(initializer) != 1 or
                any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children)):
            return None
        value = value_type(kind, raw, codec, bindings, owner, method, aliases)
        if not value:
            return None
        if mode:
            target = bindings.resolve((owner, value[1:])) if value.startswith('@global::') else None
            if (target not in bindings.classes or bindings.type_parameters.get(target) or
                    any(c in value for c in ('<', '!', '~', '?', chr(96)))):
                return None
        elif value not in SCALAR_TYPES | {'object'} and not (
                value.startswith('@external::') and bindings.exact_closed_nominal_slot(owner, value[1:])):
            return None
        values.append(value)
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
    reference = root[1] if root and root[0] == 'type' else None
    if bindings.resolve(reference) not in bindings.classes:
        return None
    return ScalarArguments(values, [None, None], [], modes)


def using_resource_parameter_vector(invocation, method, raw, codec, bindings, owner, aliases):
    """Exact declared parameters and scalar source getter in a using resource."""
    function = invocation.child_by_field_name('function')
    member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else function
    if (not member or member.type != 'identifier' or invocation.has_error or method.has_error or
            method.type != 'method_declaration'):
        return None
    # A direct resource initializer, possibly a conditional branch, is not
    # inside the using body. Do not extend inference to arbitrary captures,
    # nested invocations, or a resource declaration with earlier variables.
    current = invocation
    while current.parent and current.parent.type in ('conditional_expression', 'parenthesized_expression'):
        parent = current.parent
        if parent.type == 'conditional_expression' and current not in (
                parent.child_by_field_name('consequence'), parent.child_by_field_name('alternative')):
            return None
        current = parent
    variable = current.parent
    declaration = variable.parent if variable and variable.type == 'variable_declarator' else None
    using = declaration.parent if declaration and declaration.type == 'variable_declaration' else None
    if (not using or using.type != 'using_statement' or using.has_error or
            len([c for c in declaration.named_children if c.type == 'variable_declarator']) != 1 or
            any(c.type == 'modifier' for c in declaration.named_children) or
            [c for c in variable.named_children if c.type != 'comment' and c != variable.child_by_field_name('name')] != [current]):
        return None
    scope = using.parent
    while scope and scope != method:
        if scope.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'query_expression',
                          'for_statement', 'foreach_statement', 'using_statement', 'catch_clause'):
            return None
        scope = scope.parent
    if scope != method:
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if len(rows) not in (2, 3):
        return None
    parameters = method.child_by_field_name('parameters')
    values = []
    for row in rows:
        operands = [c for c in row.children if c.type != 'comment'] if row.type == 'argument' else []
        if len(operands) != 1:
            return None
        operand = operands[0]
        if operand.type == 'identifier':
            name = text(operand, raw, codec).removeprefix('@')
            matches = [p for p in parameters.named_children if p.type == 'parameter' and
                       (n := p.child_by_field_name('name')) and text(n, raw, codec).removeprefix('@') == name] if parameters else []
            if len(matches) != 1 or any(c.type == 'modifier' for c in matches[0].named_children):
                return None
            value = value_type(matches[0].child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)
            receiver = bindings.receiver(operand, method, owner, raw, codec, aliases or {})
            ref = bindings.receiver_reference(receiver, owner) if receiver and receiver[0] == 'type' else None
            if value in SCALAR_TYPES | {'object'}:
                if not ref or ref[1] != '#' + value:
                    return None
            elif (not value or not value.startswith('@global::') or any(c in value for c in ('!', '~', '?', '<', '[', chr(96))) or
                  not ref or bindings.resolve(ref) not in bindings.classes or
                  bindings.resolve(ref) != bindings.resolve(('', value[1:]))):
                return None
        elif operand.type == 'member_access_expression':
            value = bindings.linq_source_member_value(operand, method, owner, raw, codec, aliases or {})
            if value not in SCALAR_TYPES | {'object'}:
                return None
        else:
            return None
        values.append(value)
    if not any(v.startswith('@global::') for v in values) or not any(v in SCALAR_TYPES | {'object'} for v in values):
        return None
    return ScalarArguments(values, [None] * len(values))


def foreach_source_string_vector_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Two exact source getters on one proved foreach element, not var guessing."""
    function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
    if (invocation.type != 'invocation_expression' or not function or function.type != 'member_access_expression' or
            not args or not function.child_by_field_name('name') or
            function.child_by_field_name('name').type != 'identifier'):
        return None
    rows = [row for row in args.named_children if row.type != 'comment']
    if len(rows) != 2:
        return None
    values, first = [], None
    for row in rows:
        operands = [node for node in row.children if node.type != 'comment']
        if (row.type != 'argument' or row.child_by_field_name('name') or len(operands) != 1 or
                operands[0].type != 'member_access_expression'):
            return None
        expression = operands[0]
        receiver, member = expression.child_by_field_name('expression'), expression.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier':
            return None
        root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
        if not root or root[0] != 'type':
            return None
        # Require the exact simple foreach variable and a verified CLR
        # List<T> source getter, not the lossy legacy iteration encoding.
        loop = expression.parent
        while loop and loop != method and loop.type != 'foreach_statement':
            if loop.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'query_expression'):
                return None
            loop = loop.parent
        variable = loop.child_by_field_name('left') if loop and loop != method else None
        kind = loop.child_by_field_name('type') if variable else None
        collection = loop.child_by_field_name('right') if variable else None
        body = loop.child_by_field_name('body') if variable else None
        if (not variable or variable.type != 'identifier' or text(variable, raw, codec) != text(receiver, raw, codec) or
                not kind or kind.type != 'implicit_type' or not collection or collection.type != 'identifier' or
                not body or not body.start_byte <= expression.start_byte < body.end_byte):
            return None
        nominal = bindings.linq_source_member_value(collection, method, owner, raw, codec, aliases or {})
        if not nominal or not nominal.startswith('@external::System.Collections.Generic.List' + chr(96) + '1<'):
            return None
        element = bindings.nominal_sequence_element(nominal)
        if not element or not element.startswith('global::') or root[1][1] != element:
            return None
        if first is None:
            first = root, text(receiver, raw, codec).removeprefix('@')
        elif first != (root, text(receiver, raw, codec).removeprefix('@')):
            return None
        reference = bindings.receiver_reference(root, owner)
        target = bindings.resolve(reference)
        if target not in bindings.classes or bindings.type_parameters.get(target):
            return None
        value = bindings.scalar_member(target, text(member, raw, codec).removeprefix('@'), owner, False, reference)
        values.append(value)
    return ScalarArguments(values, [None, None]) if values == ['string', 'byte[]'] else None


def exact_external_byte_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """A single exact external byte-vector producer, not an arbitrary invocation."""
    from csharp_extension_binding import exact_external_byte_producer
    args = invocation.child_by_field_name('arguments')
    rows = [row for row in args.named_children if row.type != 'comment'] if args else []
    if (invocation.type != 'invocation_expression' or len(rows) != 1 or rows[0].type != 'argument' or
            rows[0].child_by_field_name('name')):
        return None
    operands = [child for child in rows[0].children if child.type != 'comment']
    return (ScalarArguments(['byte[]'], [None]) if len(operands) == 1 and
            exact_external_byte_producer(operands[0], method, owner, raw, codec, bindings, aliases) else None)


def using_body_byte_parameter_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """A direct declared byte[] parameter in an ordinary using body."""
    function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
    if (invocation.type != 'invocation_expression' or method.type != 'method_declaration' or
            not function or function.type != 'identifier' or not args):
        return None
    rows = [row for row in args.named_children if row.type != 'comment']
    if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
        return None
    operands = [child for child in rows[0].children if child.type != 'comment']
    operand = operands[0] if len(operands) == 1 else None
    if not operand or operand.type != 'identifier':
        return None
    parameters = method.child_by_field_name('parameters')
    matches = [p for p in parameters.named_children if p.type == 'parameter' and
               (name := p.child_by_field_name('name')) and text(name, raw, codec) == text(operand, raw, codec)] if parameters else []
    if len(matches) != 1 or value_type(matches[0].child_by_field_name('type'), raw, codec, bindings, owner, method, aliases) != 'byte[]':
        return None
    modifiers = [text(c, raw, codec) for c in matches[0].named_children if c.type == 'modifier']
    if modifiers and (modifiers != ['this'] or
                      matches[0] != next((p for p in parameters.named_children if p.type == 'parameter'), None) or
                      not any(c.type == 'modifier' and text(c, raw, codec) == 'static' for c in method.named_children)):
        return None
    current, inside_using = invocation.parent, False
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'query_expression', 'for_statement', 'foreach_statement', 'catch_clause', 'switch_statement'):
            return None
        if current.type == 'using_statement':
            body = current.child_by_field_name('body')
            if not body or not body.start_byte <= invocation.start_byte < body.end_byte:
                return None
            inside_using = True
        current = current.parent
    if not inside_using or current != method:
        return None
    root = bindings.receiver(operand, method, owner, raw, codec, aliases or {})
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not reference or reference[1] != '#byte[]':
        return None
    return ScalarArguments(['byte[]'], [None])


def using_image_resource_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """A string parameter and exact Image.FromStream var resource in its using body."""
    function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
    if invocation.type != 'invocation_expression' or method.type != 'method_declaration' or not function or function.type != 'identifier' or not args:
        return None
    rows = [row for row in args.named_children if row.type != 'comment']
    if len(rows) != 2:
        return None
    values = []
    for row in rows:
        children = [child for child in row.children if child.type != 'comment']
        if (row.type != 'argument' or row.child_by_field_name('name') or len(children) != 1 or
                children[0].type != 'identifier'):
            return None
        values.append(children[0])
    first, second = values
    parameters = method.child_by_field_name('parameters')
    matches = [p for p in parameters.named_children if p.type == 'parameter' and
               (name := p.child_by_field_name('name')) and text(name, raw, codec) == text(first, raw, codec)] if parameters else []
    if (len(matches) != 1 or any(c.type == 'modifier' for c in matches[0].named_children) or
            value_type(matches[0].child_by_field_name('type'), raw, codec, bindings, owner, method, aliases) != 'string'):
        return None
    first_root = bindings.receiver(first, method, owner, raw, codec, aliases or {})
    first_reference = bindings.receiver_reference(first_root, owner) if first_root and first_root[0] == 'type' else None
    if not first_reference or first_reference[1] != '#string':
        return None
    # Receiver inference is authoritative, but only admit this fallback for
    # an actual var resource declaration, not an unrelated nominal local.
    root = bindings.receiver(second, method, owner, raw, codec, aliases or {})
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not reference or reference[1] != 'external::System.Drawing.Image':
        return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'query_expression', 'for_statement', 'foreach_statement', 'catch_clause', 'switch_statement'):
            return None
        if current.type == 'using_statement':
            body = current.child_by_field_name('body')
            declarations = [child for child in current.named_children if child.type == 'variable_declaration']
            if not body or not body.start_byte <= invocation.start_byte < body.end_byte or len(declarations) != 1:
                return None
            declaration = declarations[0]
            variables = [child for child in declaration.named_children if child.type == 'variable_declarator']
            matched = [v for v in variables if (name := v.child_by_field_name('name')) and
                       text(name, raw, codec) == text(second, raw, codec)]
            if matched:
                kind = declaration.child_by_field_name('type')
                if len(variables) != 1 or not kind or kind.type != 'implicit_type':
                    return None
                variable = matched[0]
                initializer = next((child for child in variable.named_children
                                    if child != variable.child_by_field_name('name') and child.type != 'comment'), None)
                if bindings.static_external_image_from_stream_result(initializer, method, owner, raw, codec, aliases or {}) == reference:
                    return ScalarArguments(['string', '@' + reference[1]], [None, None])
                return None
        current = current.parent
    return None


def nested_local_lambda_capture_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Prove explicit lexical captures in one constructor local function callback."""
    from csharp_receiver_binding import anonymous_shadows, local_names, local_scope_ranges, scope_shadows, static_scope
    if (method.type != 'local_function_statement' or method.has_error or invocation.has_error or
            '+' not in owner or owner not in bindings.classes or bindings.type_parameters.get(owner) or
            static_scope(method, raw, codec)):
        return None
    outer_body = method.parent
    outer = outer_body.parent if outer_body and outer_body.type == 'block' else None
    if not outer or outer.type != 'constructor_declaration' or outer.has_error or outer.child_by_field_name('body') != outer_body:
        return None
    function = invocation.child_by_field_name('function')
    args = invocation.child_by_field_name('arguments')
    rows = [r for r in args.named_children if r.type != 'comment'] if args else []
    if not function or function.type != 'identifier' or not rows:
        return None
    operands = []
    for row in rows:
        parts = [c for c in row.children if c.type != 'comment'] if row.type == 'argument' else []
        if len(parts) != 1 or parts[0].type != 'identifier':
            return None
        operands.append(parts[0])
    current, callback, path = invocation.parent, None, []
    while current and current != method:
        if current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression',
                            'switch_statement', 'labeled_statement'):
            return None
        if current.type == 'lambda_expression':
            if callback is not None or any(c.type == 'modifier' and text(c, raw, codec) == 'static'
                                           for c in current.named_children):
                return None
            callback = current
        elif callback is not None:
            path.append(current)
        current = current.parent
    if current != method or callback is None:
        return None
    inner_names, outer_names = local_names(method, raw, codec), local_names(outer_body, raw, codec)
    inner_ranges, outer_ranges = local_scope_ranges(method, raw, codec), local_scope_ranges(outer_body, raw, codec)
    if None in (inner_names, outer_names, inner_ranges, outer_ranges):
        return None
    params = outer.child_by_field_name('parameters')
    parameters = [p for p in params.named_children if p.type == 'parameter'] if params else []
    values = []
    for operand in operands:
        spelling = text(operand, raw, codec).removeprefix('@')
        shadow = anonymous_shadows(operand, method, raw, codec)
        if shadow is None or spelling in shadow:
            return None
        # A simple local's explicit type is only usable in its own
        # ancestor block after declaration; opaque header/pattern shadows
        # reject a fallback to an outer declaration.
        entry, context, declaration_block, boundary = None, method, None, callback.start_byte
        for scope in path:
            if scope.type == 'foreach_statement':
                name = scope.child_by_field_name('left')
                if not name or name.type != 'identifier' or text(name, raw, codec).removeprefix('@') == spelling:
                    return None
            if scope.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(scope, spelling, raw, codec) is not False:
                return None
            if scope.type == 'block' and (entry := bindings.local_declarations(scope, raw, codec).get(spelling)):
                declaration_block = scope
                if inner_ranges.get(spelling) != ((scope.start_byte, scope.end_byte),):
                    return None
                break
        if entry is None:
            if spelling in inner_names:
                return None
            context, boundary = outer, method.start_byte
            entry = bindings.local_declarations(outer_body, raw, codec).get(spelling)
            if entry:
                declaration_block = outer_body
                if outer_ranges.get(spelling) != ((outer_body.start_byte, outer_body.end_byte),):
                    return None
            else:
                if spelling in outer_names:
                    return None
                matching = [p for p in parameters if (name := p.child_by_field_name('name')) and
                            text(name, raw, codec).removeprefix('@') == spelling]
                if len(matching) != 1 or any(c.type == 'modifier' for c in matching[0].named_children):
                    return None
                kind = matching[0].child_by_field_name('type')
        if entry:
            statement, declaration, variables, variable = entry
            kind = declaration.child_by_field_name('type')
            name = variable.child_by_field_name('name')
            if (not declaration_block or statement.end_byte > boundary or len(variables) != 1 or
                    not kind or kind.type == 'implicit_type' or
                    any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children) or
                    len([c for c in variable.named_children if c != name and c.type != 'comment']) != 1):
                return None
        value = value_type(kind, raw, codec, bindings, owner, context, aliases)
        if (value not in SCALAR_TYPES | {'object'} and not (value and value.startswith('@external::') and
                value[11:] not in bindings.types and bindings.external_types.get(value[11:], (None,))[0] == 'class')):
            return None
        values.append(value)
    result = ScalarArguments(values, [None] * len(values))
    result.nested_lambda_capture = True
    return result


def scoped_ilist_source_string_pair(invocation, method, raw, codec, bindings, owner, aliases):
    """Two exact source strings from a parameter and its closed IList<T> peer."""
    from csharp_receiver_binding import generic_parts
    fn, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
    if (invocation.type != 'invocation_expression' or invocation.has_error or method.has_error or
            method.type != 'method_declaration' or not fn or fn.type != 'identifier' or not args):
        return None
    rows = [r for r in args.named_children if r.type != 'comment']
    if len(rows) != 2:
        return None
    values = []
    for row in rows:
        children = [c for c in row.children if c.type != 'comment']
        if row.type != 'argument' or row.child_by_field_name('name') or len(children) != 1 or children[0].type != 'member_access_expression':
            return None
        values.append(children[0])
    first, second = values
    source, first_member = first.child_by_field_name('expression'), first.child_by_field_name('name')
    indexer, second_member = second.child_by_field_name('expression'), second.child_by_field_name('name')
    if (not source or source.type != 'identifier' or not indexer or indexer.type != 'element_access_expression' or
            not first_member or first_member.type != 'identifier' or not second_member or second_member.type != 'identifier'):
        return None
    collection, subscript = indexer.child_by_field_name('expression'), indexer.child_by_field_name('subscript')
    items = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
    keys = [c for c in items[0].children if c.type != 'comment'] if len(items) == 1 and items[0].type == 'argument' else []
    if not collection or collection.type != 'identifier' or len(keys) != 1 or keys[0].type != 'identifier':
        return None
    index = keys[0]
    # The index is a direct, explicitly typed Int32 for-loop declaration.
    # No captured/nested lambda, switch, using or arbitrary inferred local.
    current, loop = invocation.parent, None
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'query_expression', 'switch_statement', 'switch_section', 'foreach_statement',
                            'using_statement', 'catch_clause', 'labeled_statement'):
            return None
        if current.type == 'for_statement':
            if loop is not None:
                return None
            loop = current
        current = current.parent
    if current != method or not loop:
        return None
    initializer = loop.child_by_field_name('initializer')
    kind = initializer.child_by_field_name('type') if initializer and initializer.type == 'variable_declaration' else None
    variables = [c for c in initializer.named_children if c.type == 'variable_declarator'] if initializer else []
    name = variables[0].child_by_field_name('name') if len(variables) == 1 else None
    if (not kind or kind.type != 'predefined_type' or text(kind, raw, codec) != 'int' or not name or
            text(name, raw, codec).removeprefix('@') != text(index, raw, codec).removeprefix('@') or
            bindings.receiver(index, method, owner, raw, codec, aliases or {}) != ('type', (owner, '#int'))):
        return None

    def parameter(node):
        spelling = text(node, raw, codec).removeprefix('@')
        parameters = method.child_by_field_name('parameters')
        matches = [p for p in parameters.named_children if p.type == 'parameter' and
                   (n := p.child_by_field_name('name')) and text(n, raw, codec).removeprefix('@') == spelling] if parameters else []
        if len(matches) != 1 or any(c.type == 'modifier' for c in matches[0].named_children):
            return None
        return value_type(matches[0].child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)

    definition = 'System.Collections.Generic.IList' + chr(96) + '1'
    ref = bindings.declared_nominal_collection_reference(collection, method, owner, raw, codec, aliases or {},
                                                         {definition}, allow_nominal=True, allow_for_index=True)
    parts = generic_parts(ref[1]) if ref else None
    info = bindings.external_types.get(definition)
    if (not parts or parts[0] != 'external::' + definition or len(parts[1]) != 1 or
            parameter(collection) != '@' + ref[1] or not info or info[0] != 'interface' or
            definition in bindings.types or len(info) <= 17 or type(info[17]) is not int or info[17] != 0):
        return None
    slot = parts[1][0]
    if (not slot.startswith('global::') or any(c in slot for c in '!~?<>[]') or
            bindings.external_interface_sequence_element(ref, None) != slot):
        return None
    # The IList declaration's own indexer proof is complete. Its known
    # ICollection/IEnumerable ancestors must not add an indexer or Item.
    allowed = {'System.Collections.Generic.ICollection' + chr(96) + '1',
               'System.Collections.Generic.IEnumerable' + chr(96) + '1', 'System.Collections.IEnumerable'}
    pending = [b for b in info[1] if b] + [base for base, _ in info[7][1]]
    seen = set()
    while pending:
        parent = pending.pop()
        if parent in seen:
            continue
        seen.add(parent)
        data = bindings.external_types.get(parent)
        if (parent not in allowed or parent in bindings.types or not data or data[0] != 'interface' or
                data[3] != '' or 'Item' in data[2] or len(data) > 9 and data[9] is not None or
                len(data) > 17 and data[17] is not None):
            return None
        pending.extend(b for b in data[1] if b)
        if len(data) > 7:
            pending.extend(base for base, _ in data[7][1])
    target = bindings.resolve((owner, slot))
    first_root = bindings.receiver(source, method, owner, raw, codec, aliases or {})
    first_ref = bindings.receiver_reference(first_root, owner) if first_root and first_root[0] == 'type' else None
    if (target not in bindings.classes or parameter(source) != '@' + slot or not first_ref or
            bindings.resolve(first_ref) != target):
        return None
    if (bindings.scalar_member(target, text(first_member, raw, codec).removeprefix('@'), owner, False, (owner, slot)) != 'string' or
            bindings.scalar_member(target, text(second_member, raw, codec).removeprefix('@'), owner, False, (owner, slot)) != 'string'):
        return None
    return ScalarArguments(['string', 'string'], [None, None])


def labelled_loop_list_arguments(invocation, method, raw, codec, bindings, owner, aliases, blocks):
    """An explicit closed List<T> local and Int32 argument in a labeled loop block."""
    from csharp_receiver_binding import generic_parts, local_scope_ranges, scope_shadows
    fn, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
    if (invocation.type != 'invocation_expression' or invocation.has_error or method.has_error or
            method.type != 'method_declaration' or not fn or fn.type != 'identifier' or not args):
        return None
    rows = [r for r in args.named_children if r.type != 'comment']
    if len(rows) != 2:
        return None
    operands = []
    for row in rows:
        values = [c for c in row.children if c.type != 'comment']
        if row.type != 'argument' or row.child_by_field_name('name') or len(values) != 1:
            return None
        operands.append(values[0])
    first, second = operands
    if first.type != 'identifier' or second.type not in ('identifier', 'integer_literal'):
        return None
    label = loop = False
    scopes = []
    current = invocation.parent
    while current and current != method:
        if current.type in ('switch_statement', 'switch_section', 'lambda_expression', 'anonymous_method_expression',
                            'local_function_statement', 'query_expression', 'using_statement', 'catch_clause'):
            return None
        if current.type == 'labeled_statement':
            statements = [c for c in current.named_children if c.type not in ('identifier', 'comment')]
            if len(statements) != 1:
                return None
            if statements[0].type == 'block':
                label = True
            elif not (label and loop and statements[0].type == 'for_statement' and statements[0] in scopes):
                # An outer restart label may directly label the already
                # examined for loop. The inner labeled block and lexical
                # local proof are still mandatory; no other labeled
                # statement or unproved loop can extend the route.
                return None
        if current.type in ('for_statement', 'foreach_statement'):
            loop = True
            scopes.append(current)
        current = current.parent
    if current != method or not label or not loop:
        return None
    ranges = local_scope_ranges(method, raw, codec)
    if ranges is None:
        return None

    def declaration(node):
        spelling = text(node, raw, codec).removeprefix('@')
        for scope in scopes:
            if scope.type == 'foreach_statement':
                item = scope.child_by_field_name('left')
                if not item or item.type != 'identifier' or text(item, raw, codec).removeprefix('@') == spelling:
                    return None
            elif scope_shadows(scope, spelling, raw, codec) is not False:
                return None
        # Exact lexical type, not a reachability or value inference. The
        # only declaration must belong to a genuine enclosing block and
        # occur before the use. Goto cannot change a local's static type.
        for block in blocks:
            entry = bindings.local_declarations(block, raw, codec).get(spelling)
            if entry:
                statement, declared, variables, variable = entry
                if (ranges.get(spelling) != ((block.start_byte, block.end_byte),) or
                        statement.end_byte > invocation.start_byte or len(variables) != 1 or
                        any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children)):
                    return None
                kind = declared.child_by_field_name('type')
                initializer = [c for c in variable.named_children if c != variable.child_by_field_name('name') and c.type != 'comment']
                value = value_type(kind, raw, codec, bindings, owner, method, aliases)
                return (value, initializer[0]) if kind and kind.type != 'implicit_type' and len(initializer) == 1 else None
        return None

    declared = declaration(first)
    if not declared:
        return None
    value, initializer = declared
    parts = generic_parts(value) if value else None
    definition = 'System.Collections.Generic.List' + chr(96) + '1'
    info = bindings.external_types.get(definition)
    if (not parts or parts[0] != '@external::' + definition or len(parts[1]) != 1 or
            not info or info[0] != 'class' or info[1][:1] != ('System.Object',) or
            definition in bindings.types or not bindings.exact_closed_nominal_slot(owner, value[1:]) or
            initializer.type != 'object_creation_expression' or
            value_type(initializer.child_by_field_name('type'), raw, codec, bindings, owner, method, aliases) != value):
        return None
    if second.type == 'integer_literal':
        scalar = numeric_literal_type(second.type, text(second, raw, codec))
    else:
        declared = declaration(second)
        scalar = declared[0] if declared else None
    if scalar != 'int':
        return None
    arguments = ScalarArguments([value, 'int'], [None, None])
    arguments.labelled_loop_list = True
    return arguments

def nullable_parameter_value_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Direct exact CLR Nullable<T>.Value arguments from ordinary parameters."""
    from csharp_receiver_binding import local_names, anonymous_shadows
    if (method.type != 'method_declaration' or invocation.has_error or
            method.has_error or invocation.type != 'invocation_expression'):
        return None
    arguments = invocation.child_by_field_name('arguments')
    rows = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
    parameters = method.child_by_field_name('parameters')
    if len(rows) != 2 or not parameters:
        return None
    for row in rows:
        operands = [c for c in row.children if c.type != 'comment']
        if row.type != 'argument' or len(operands) != 1 or operands[0].type != 'member_access_expression':
            return None
        leaf = operands[0].child_by_field_name('name')
        if not leaf or leaf.type != 'identifier' or text(leaf, raw, codec) != 'Value':
            return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement'):
            return None
        current = current.parent
    if current != method:
        return None
    declared = {}
    for parameter in parameters.named_children:
        name, kind = parameter.child_by_field_name('name'), parameter.child_by_field_name('type')
        if (parameter.type == 'parameter' and name and kind and kind.type == 'nullable_type' and
                not any(c.type == 'modifier' for c in parameter.named_children)):
            declared[text(name, raw, codec).removeprefix('@')] = kind
    shadow, scoped = local_names(method.child_by_field_name('body'), raw, codec), anonymous_shadows(invocation, method, raw, codec)
    if shadow is None or scoped is None:
        return None
    nullable = 'System.Nullable' + chr(96) + '1'
    info = bindings.external_types.get(nullable, ())
    if len(info) <= 8 or 'Value' not in info[2] or info[8].get('Value') != 0:
        return None
    values, names = [], set()
    for row in rows:
        operands = [c for c in row.children if c.type != 'comment']
        if row.type != 'argument' or len(operands) != 1:
            return None
        node = operands[0]
        if node.type != 'member_access_expression':
            return None
        instance, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if (not instance or instance.type != 'identifier' or not member or member.type != 'identifier' or
                text(member, raw, codec) != 'Value'):
            return None
        spelling = text(instance, raw, codec).removeprefix('@')
        if spelling not in declared or spelling in names or spelling in shadow | scoped:
            return None
        reference = bindings.reference(declared[spelling], owner, method, raw, codec, aliases or {})
        root = bindings.receiver(instance, method, owner, raw, codec, aliases or {})
        actual = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not reference or actual != reference:
            return None
        value = bindings.external_nullable_underlying('@' + reference[1])
        if not value:
            return None
        names.add(spelling)
        values.append(value)
    result = ScalarArguments(values, [None]*2)
    result.nullable_parameter_vector = True
    return result

def guarded_out_callback_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Exact positional operands for a captured explicit out receiver."""
    from csharp_receiver_binding import local_scope_ranges
    function = invocation.child_by_field_name('function')
    receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
    member = function.child_by_field_name('name') if receiver else None
    if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
            not bindings.captured_guard_out_kind(receiver, method, raw, codec)):
        return None
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
    ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    target = bindings.resolve(ref)
    if target not in bindings.classes or bindings.type_parameters.get(target) or any(c in ref[1] for c in '<!~?['):
        return None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if not args:
        return None
    if not rows:
        result = ScalarArguments([], [])
        result.guarded_out_callback = target
        return result
    if len(rows) != 2:
        return None
    parts = [[c for c in row.children if c.type != 'comment'] if row.type == 'argument' else [] for row in rows]
    if (len(parts[0]) != 1 or parts[0][0].type != 'identifier' or len(parts[1]) != 2 or
            parts[1][0].type != 'ref' or parts[1][1].type != 'identifier'):
        return None
    current, block = invocation.parent, None
    while current and current != method:
        if current.type == 'block':
            if block is not None:
                return None
            block = current
        elif current.type == 'lambda_expression':
            if not block or current.child_by_field_name('body') != block:
                return None
            break
        elif current.type in ('if_statement', 'switch_statement', 'for_statement', 'foreach_statement',
                              'while_statement', 'do_statement', 'using_statement', 'catch_clause',
                              'local_function_statement', 'query_expression', 'anonymous_method_expression'):
            return None
        current = current.parent
    if current is None or current == method or not block:
        return None
    ranges = local_scope_ranges(current, raw, codec)
    values = []
    for operand in (parts[0][0], parts[1][1]):
        spelling = text(operand, raw, codec).removeprefix('@')
        entry = bindings.local_declarations(block, raw, codec).get(spelling)
        if not entry or not ranges or ranges.get(spelling) != ((block.start_byte, block.end_byte),):
            return None
        statement, declaration, variables, variable = entry
        kind, name = declaration.child_by_field_name('type'), variable.child_by_field_name('name')
        initializer = [c for c in variable.named_children if c != name and c.type != 'comment']
        if (statement.end_byte > invocation.start_byte or len(variables) != 1 or len(initializer) != 1 or
                not kind or kind.type == 'implicit_type' or
                any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children)):
            return None
        value = value_type(kind, raw, codec, bindings, owner, method, aliases)
        if not value:
            return None
        values.append(value)
    list_type = '@external::System.Collections.Generic.List' + chr(96) + '1<'
    if not values[0].startswith(list_type) or values[1] != 'string':
        return None
    element = bindings.nominal_sequence_element(values[0])
    if not element or not element.startswith('global::') or not bindings.exact_closed_nominal_slot(owner, element):
        return None
    result = ScalarArguments(values, [None, None], modes=['', 'ref'])
    result.guarded_out_callback = target
    return result


def captured_loop_scalar_argument(invocation, method, raw, codec, bindings, owner, aliases):
    """One explicitly typed loop-block local captured by an ordinary callback."""
    from csharp_receiver_binding import anonymous_shadows, local_scope_ranges, scope_shadows
    if method.type != 'method_declaration' or method.has_error or invocation.has_error:
        return None
    function = invocation.child_by_field_name('function')
    receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
    member = function.child_by_field_name('name') if receiver else None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    operands = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
    if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
            len(operands) != 1 or operands[0].type != 'identifier'):
        return None
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
    ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    target = bindings.resolve(ref)
    if target not in bindings.classes or bindings.type_parameters.get(target) or any(c in ref[1] for c in '<!~?['):
        return None
    operand, spelling = operands[0], text(operands[0], raw, codec).removeprefix('@')
    shadows = anonymous_shadows(operand, method, raw, codec)
    if shadows is None or spelling in shadows:
        return None
    current, callback = operand.parent, None
    while current and current != method:
        if current.type == 'lambda_expression':
            if callback is not None or current.has_error or any(c.type == 'modifier' and text(c, raw, codec) == 'static'
                                                             for c in current.named_children):
                return None
            callback = current
        elif current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression',
                              'switch_statement', 'labeled_statement'):
            return None
        if current.type == 'foreach_statement':
            variable = current.child_by_field_name('left')
            if not variable or variable.type != 'identifier' or text(variable, raw, codec).removeprefix('@') == spelling:
                return None
        elif current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                current, spelling, raw, codec) is not False:
            return None
        if callback is not None and current.type == 'block' and (entry := bindings.local_declarations(current, raw, codec).get(spelling)):
            # Only directly declared outer loop locals, not guessed
            # closure values or a local from an unrelated branch.
            loop = current.parent
            if (not loop or loop.type not in ('for_statement', 'foreach_statement') or
                    loop.child_by_field_name('body') != current):
                return None
            ranges = local_scope_ranges(method, raw, codec)
            statement, declaration, variables, variable = entry
            kind, name = declaration.child_by_field_name('type'), variable.child_by_field_name('name')
            if (not ranges or ranges.get(spelling) != ((current.start_byte, current.end_byte),) or
                    statement.end_byte > callback.start_byte or len(variables) != 1 or
                    not kind or kind.type == 'implicit_type' or
                    any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children) or
                    len([c for c in variable.named_children if c != name and c.type != 'comment']) != 1):
                return None
            value = value_type(kind, raw, codec, bindings, owner, method, aliases)
            if value not in SCALAR_TYPES:
                return None
            result = ScalarArguments([value], [None])
            result.captured_loop_scalar = target
            return result
        current = current.parent
    return None


def interface_callback_nominal_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Exact declared parameter and closed source indexer inside a callback."""
    from csharp_receiver_binding import anonymous_shadows
    if method.type != 'method_declaration' or method.has_error or invocation.has_error:
        return None
    function = invocation.child_by_field_name('function')
    receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
    member = function.child_by_field_name('name') if receiver else None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    parts = [[c for c in row.children if c.type != 'comment'] if row.type == 'argument' else [] for row in rows]
    if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
            len(parts) != 2 or any(len(p) != 1 for p in parts) or
            parts[0][0].type != 'identifier' or parts[1][0].type != 'element_access_expression'):
        return None
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    target = bindings.resolve(reference)
    if (bindings.kinds.get(target) != 'interface' or bindings.type_parameters.get(target) or
            any(c in reference[1] for c in '<!~?[')):
        return None
    first, index = parts[0][0], parts[1][0]
    spelling = text(first, raw, codec).removeprefix('@')
    current, callback = first.parent, None
    while current and current != method:
        if current.type == 'lambda_expression':
            if callback is not None or any(c.type == 'modifier' and text(c, raw, codec) == 'static'
                                           for c in current.named_children):
                return None
            callback = current
        elif current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression'):
            return None
        current = current.parent
    if current != method or callback is None:
        return None
    shadows = anonymous_shadows(first, method, raw, codec)
    if shadows is None or spelling in shadows:
        return None
    params = method.child_by_field_name('parameters')
    matching = [p for p in params.named_children if p.type == 'parameter' and
                (name := p.child_by_field_name('name')) and text(name, raw, codec).removeprefix('@') == spelling] if params else []
    if len(matching) != 1 or any(c.type == 'modifier' for c in matching[0].named_children):
        return None
    declared = bindings.reference(matching[0].child_by_field_name('type'), owner, method, raw, codec, aliases or {})
    root = bindings.receiver(first, method, owner, raw, codec, aliases or {})
    actual = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    first_type = bindings.resolve(declared)
    if not first_type or first_type != bindings.resolve(actual):
        return None
    second = bindings.source_indexer_result_reference(index, method, owner, raw, codec, aliases or {})
    if not second:
        # The index argument is a direct typed local in the same callback
        # block. Its declared scalar type does not need contextual lambda
        # parameter inference (e.g. string key = entry.Key).
        from csharp_receiver_binding import local_scope_ranges
        subscript = index.child_by_field_name('subscript')
        entries = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
        keys = [c for c in entries[0].children if c.type != 'comment'] if len(entries) == 1 and entries[0].type == 'argument' else []
        block = callback.child_by_field_name('body')
        if not block or block.type != 'block' or len(keys) != 1 or keys[0].type != 'identifier':
            return None
        key = text(keys[0], raw, codec).removeprefix('@')
        ranges = local_scope_ranges(callback, raw, codec)
        entry = bindings.local_declarations(block, raw, codec).get(key)
        if not entry or not ranges or ranges.get(key) != ((block.start_byte, block.end_byte),):
            return None
        statement, declaration, variables, variable = entry
        kind, name = declaration.child_by_field_name('type'), variable.child_by_field_name('name')
        if (not kind or kind.type != 'predefined_type' or text(kind, raw, codec) != 'string' or
                statement.end_byte > index.start_byte or len(variables) != 1 or
                any(c.type not in ('variable_declaration',';','comment') for c in statement.children) or
                len([c for c in variable.named_children if c != name and c.type != 'comment']) != 1):
            return None
        instance = index.child_by_field_name('expression')
        ref = bindings.closed_source_indexer_receiver(instance, method, owner, raw, codec, aliases or {}) if instance else None
        definition = bindings.resolve(ref)
        match = bindings.closed_source_indexer_match(ref, bindings.source_indexers.get(definition), ['string'], 1, owner) if ref else None
        second = bindings.substitute(ref, match[4]) if match else None
    second_type = bindings.resolve(second)
    if any(t not in bindings.classes or bindings.type_parameters.get(t) or
           t in bindings.incomplete_type_bases for t in (first_type, second_type)):
        return None
    result = ScalarArguments(['@global::' + first_type.replace('+','.'), '@global::' + second_type.replace('+','.')], [None,None])
    result.interface_callback_nominal = target
    return result


def source_control_point_vector_arguments(invocation, method, raw, codec, bindings, owner, aliases):
    """Exact this, external class local, inherited Control transform vector."""
    from csharp_receiver_binding import static_scope
    if method.type != 'method_declaration' or method.has_error or invocation.has_error or static_scope(method, raw, codec):
        return None
    function = invocation.child_by_field_name('function')
    receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
    member = function.child_by_field_name('name') if receiver else None
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    parts = [[c for c in row.children if c.type != 'comment'] if row.type == 'argument' else [] for row in rows]
    if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
            len(parts) != 3 or any(len(p) != 1 for p in parts) or parts[0][0].type != 'this' or
            parts[1][0].type != 'identifier' or parts[2][0].type != 'invocation_expression' or
            owner not in bindings.classes or bindings.type_parameters.get(owner)):
        return None
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression','anonymous_method_expression','local_function_statement','query_expression'):
            return None
        current = current.parent
    if current != method:
        return None
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
    ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    target = bindings.resolve(ref)
    if target not in bindings.classes or bindings.type_parameters.get(target) or any(c in ref[1] for c in '<!~?['):
        return None
    second = bindings.external_expression_reference(parts[1][0], method, owner, raw, codec, aliases or {})
    if (not second or not second[1].startswith('external::') or second[1][10:] in bindings.types or
            bindings.external_types.get(second[1][10:], (None,))[0] != 'class'):
        return None
    point = bindings.source_control_point_screen_result(parts[2][0], method, owner, raw, codec, aliases or {})
    if not point:
        return None
    result = ScalarArguments(['@global::' + owner.replace('+','.'), '@' + second[1], point], [None]*3)
    result.source_control_point_vector = target
    return result


def scalar_arguments(invocation, method, raw, codec, bindings=None, owner=None, aliases=None, contextual_pair=None, inferred_out=None, extension_context=None, nominal_context=False):
    if bindings and owner and contextual_pair is None and inferred_out is None and extension_context is None:
        nullable = nullable_parameter_value_arguments(invocation, method, raw, codec, bindings, owner, aliases)
        if nullable is not None:
            return nullable
    if bindings and owner and contextual_pair is None and inferred_out is None and extension_context is None:
        captured = nested_local_lambda_capture_arguments(invocation, method, raw, codec, bindings, owner, aliases)
        if captured is not None:
            return captured
    if bindings and owner and contextual_pair is None and inferred_out is None and extension_context is None:
        byte_argument = exact_external_byte_argument(invocation, method, raw, codec, bindings, owner, aliases)
        if byte_argument is not None:
            return byte_argument
        vector_parameter = using_body_byte_parameter_argument(invocation, method, raw, codec, bindings, owner, aliases)
        if vector_parameter is not None:
            return vector_parameter
        image_resource = using_image_resource_arguments(invocation, method, raw, codec, bindings, owner, aliases)
        if image_resource is not None:
            return image_resource
        foreach_vector = foreach_source_string_vector_arguments(invocation, method, raw, codec, bindings, owner, aliases)
        if foreach_vector is not None:
            return foreach_vector
        resource = using_resource_parameter_vector(invocation, method, raw, codec, bindings, owner, aliases)
        if resource is not None:
            return resource
    if bindings and owner and contextual_pair is None and inferred_out is None:
        predicate = bindings.contextual_generic_predicate_arguments(invocation, method, owner, raw, codec, aliases or {})
        if predicate is not None:
            return predicate
    if bindings and contextual_pair is None and inferred_out is None:
        proved = bindings.proven_nominal_arguments.get(invocation.id)
        if proved is not None:
            return list(proved)
    if (bindings and owner and contextual_pair is None and inferred_out is None and
            extension_context is None and (open_values := (open_caller_generic_arguments(
                invocation, method, raw, codec, bindings, owner, aliases) or unconstrained_explicit_lexical_slot_argument(
                invocation, method, raw, codec, bindings, owner, aliases) or declared_params_forwarding_arguments(
                invocation, method, raw, codec, bindings, owner, aliases) or open_constructor_caller_argument(
                invocation, method, raw, codec, bindings, owner, aliases) or class_slot_explicit_instance_arguments(
                invocation, method, raw, codec, bindings, owner, aliases) or explicit_open_caller_forwarding(
                invocation, method, raw, codec, bindings, owner, aliases) or exact_open_caller_single_argument(
                invocation, method, raw, codec, bindings, owner, aliases) or implicit_open_caller_argument(
                invocation, method, raw, codec, bindings, owner, aliases) or inferred_class_slot_argument(
                invocation, method, raw, codec, bindings, owner, aliases) or own_open_pair_slot_argument(
                invocation, method, raw, codec, bindings, owner, aliases) or own_class_slot_arguments(
                invocation, method, raw, codec, bindings, owner, aliases))) is not None):
        return open_values
    if bindings and owner and contextual_pair is None and inferred_out is None and extension_context is None:
        captured_alias = exact_captured_source_alias_argument(invocation, method, raw, codec, bindings, owner, aliases)
        if captured_alias is not None:
            return captured_alias
    parameters = method.child_by_field_name('parameters')
    parameter_types, parameter_names = {}, set()
    first_parameter = next((c for c in parameters.named_children if c.type == 'parameter'), None) if parameters else None
    for parameter in parameters.named_children if parameters else ():
        if parameter.type != 'parameter':
            continue
        name, kind = parameter.child_by_field_name('name'), parameter.child_by_field_name('type')
        if name:
            parameter_names.add(text(name, raw, codec).removeprefix('@'))
        modifiers = [text(c, raw, codec) for c in parameter.named_children if c.type == 'modifier']
        if (parameter == first_parameter and modifiers == ['this'] and method.type == 'method_declaration' and
                any(c.type == 'modifier' and text(c, raw, codec) == 'static' for c in method.named_children)):
            modifiers = []  # An explicit extension receiver parameter is an ordinary typed value inside its method.
        if modifiers and (len(modifiers) != 1 or modifiers[0] not in ('ref', 'out', 'in')):
            continue
        value = value_type(kind, raw, codec, bindings, owner, method, aliases)
        if name and value:
            parameter_types[text(name, raw, codec).removeprefix('@')] = value

    from csharp_receiver_binding import ReceiverBindings, local_names, scalar_tuple_item, static_scope

    if bindings and owner and not contextual_pair and inferred_out is None and extension_context is None:
        captured_ref = captured_local_source_ref_arguments(invocation, method, raw, codec, bindings, owner, aliases)
        if captured_ref is not None:
            return captured_ref

    blocks, switch_names, switch_sections, current = [], set(), [], invocation
    setter_value = False
    proved_context = False
    literal_only = False
    labelled_scope = False
    while current != method:
        current = current.parent
        if current == method and current.type == 'local_function_statement':
            break
        if contextual_pair and current == contextual_pair[0]:
            proved_context = True
            continue
        if current and current.type == 'lambda_expression' and bindings and (
                current.id in bindings.contextual_event_parameters or current.id in bindings.contextual_parameters):
            # A proved contextual lambda can carry an exact receiver. An
            # ordinary zero-argument member call needs no captured argument
            # inference; explicit generics, nonempty and nested unknown
            # lambda scopes still require separate proofs.
            function = invocation.child_by_field_name('function')
            args = invocation.child_by_field_name('arguments')
            member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
            if member and member.type == 'identifier' and args and not any(c.type != 'comment' for c in args.named_children):
                return []
            # A selected source Action<T> callback fixes its implicit
            # parameter independently of this inner call. A readable own
            # source member's direct scalar getter is also independent of
            # the callback, after ordinary lexical shadow checks.
            binding = bindings.contextual_parameters.get(current.id)
            receiver = function.child_by_field_name('expression') if member else None
            parameter = current.child_by_field_name('parameters')
            rows = [c for c in args.named_children if c.type != 'comment'] if args else []
            operands = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
            if (binding and receiver and receiver.type == 'identifier' and parameter and parameter.type == 'implicit_parameter' and
                    member.type == 'identifier' and len(operands) == 1 and operands[0].type == 'member_access_expression' and
                    text(receiver, raw, codec).removeprefix('@') == binding[0] and
                    text(parameter, raw, codec).removeprefix('@') == binding[0] and
                    bindings.resolve(binding[1]) in bindings.classes and not invocation.has_error and not method.has_error and
                    not static_scope(method, raw, codec)):
                scope = current
                while scope and scope != method:
                    if (scope.type in ('anonymous_method_expression','local_function_statement','query_expression') or
                            scope.type == 'lambda_expression' and (scope != current or any(
                                c.type == 'modifier' and text(c, raw, codec) == 'static' for c in scope.named_children))):
                        break
                    scope = scope.parent
                operand = operands[0]
                root, getter = operand.child_by_field_name('expression'), operand.child_by_field_name('name')
                if (scope == method and root and root.type == 'identifier' and getter and getter.type == 'identifier' and
                        text(root, raw, codec).removeprefix('@') != binding[0]):
                    capture = text(root, raw, codec).removeprefix('@')
                    names = local_names(method, raw, codec)
                    if (names is not None and (owner,capture) in bindings.scalar_members and
                            bindings.implicit_member(root, method, owner, raw, codec, names)):
                        nominal = bindings.scalar_member(owner, capture, owner, False)
                        target = bindings.resolve((owner, nominal[1:])) if nominal and nominal.startswith('@global::') else None
                        if target in bindings.classes:
                            from csharp_extension_binding import captured_index_type
                            value = captured_index_type(operand, method, owner, raw, codec, bindings, aliases or {})
                            if value in ('int','string'):
                                return ScalarArguments([value], [None])
        if (current and current.type == 'lambda_expression' and bindings and owner and
                not contextual_pair and inferred_out is None and extension_context is None):
            # A source static scalar member is independent of callback
            # parameter inference. The declaration and every lexical shadow
            # are checked before using its exact compile-time type.
            function = invocation.child_by_field_name('function')
            args = invocation.child_by_field_name('arguments')
            rows = [c for c in args.named_children if c.type != 'comment'] if args else []
            from csharp_receiver_binding import anonymous_shadows
            scope, valid_scope = current, True
            while scope and scope != method:
                if (scope.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression') or
                        scope.type == 'lambda_expression' and (scope != current or any(
                            c.type == 'modifier' and text(c, raw, codec) == 'static' for c in scope.named_children))):
                    valid_scope = False
                    break
                scope = scope.parent
            if (valid_scope and scope == method and function and function.type == 'identifier' and rows and
                    not invocation.has_error and not method.has_error and
                    anonymous_shadows(function, method, raw, codec) is not None):
                values = []
                for row in rows:
                    parts = [c for c in row.children if c.type != 'comment'] if row.type == 'argument' else []
                    if len(parts) != 1 or parts[0].type != 'member_access_expression':
                        break
                    value = bindings.static_source_member_value(parts[0], method, owner, raw, codec, aliases or {})
                    if type(value) is not str or value not in SCALAR_TYPES:
                        break
                    values.append(value)
                else:
                    return ScalarArguments(values, [None] * len(values))
        if current and current.type == 'lambda_expression' and bindings and owner and not contextual_pair:
            # Explicitly created source receiver and named bool literals
            # carry no captured argument types. Preserve the names for
            # exact optional-slot applicability across the full group.
            function = invocation.child_by_field_name('function')
            args = invocation.child_by_field_name('arguments')
            instance = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
            member = function.child_by_field_name('name') if instance else None
            if (instance and instance.type == 'object_creation_expression' and not instance.has_error and
                    member and member.type == 'identifier' and args and not invocation.has_error):
                reference = bindings.reference(instance.child_by_field_name('type'), owner, method, raw, codec, aliases or {})
                target = bindings.resolve(reference)
                rows = [c for c in args.named_children if c.type != 'comment']
                if target in bindings.classes and not bindings.type_parameters.get(target) and rows:
                    for row in rows:
                        label = row.child_by_field_name('name') if row.type == 'argument' else None
                        values = [c for c in row.children if c != label and c.type not in (':', 'comment')]
                        if not label or len(values) != 1 or values[0].type != 'boolean_literal':
                            break
                    else:
                        return positional_literal_arguments(invocation, raw, codec, allow_named=True)
        if current and current.type == 'lambda_expression' and bindings and owner and not contextual_pair:
            # No captured argument can affect this call: its instance is
            # explicitly created and its method type arguments are explicit.
            function = invocation.child_by_field_name('function')
            args = invocation.child_by_field_name('arguments')
            if function and function.type == 'member_access_expression' and args and not any(
                    c.type != 'comment' for c in args.named_children):
                instance, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
                if instance and instance.type == 'object_creation_expression' and member and member.type == 'generic_name':
                    items = next((c for c in member.named_children if c.type == 'type_argument_list'), None)
                    types = [value_type(c, raw, codec, bindings, owner, method, aliases)
                             for c in items.named_children if c.type != 'comment'] if items else []
                    if types and all(types):
                        return ScalarArguments([], [], types)
        if not current or current.type in ('lambda_expression', 'anonymous_method_expression',
                'local_function_statement'):
            return None
        if current.type in ('for_statement', 'foreach_statement', 'using_statement', 'catch_clause'):
            literal_only = True
        if current.type == 'labeled_statement':
            labelled_scope = True
        if (method.type in ('property_declaration', 'indexer_declaration') and current.type == 'accessor_declaration' and
                any(c.type in ('set', 'init') for c in current.children)):
            setter_value = True
        if current.type == 'switch_section':
            switch_sections.append(current)
        if current.type == 'switch_statement':
            names = local_names(current, raw, codec)
            if names is None:
                return None
            switch_names.update(names)
        if current.type == 'block':
            blocks.append(current)
    if contextual_pair and not proved_context:
        return None

    def exact_tuple_out_call(args, function):
        if not bindings or not owner or not args or not function or function.type != 'member_access_expression':
            return False
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type != 'identifier':
            return False
        if not any(c.type == 'argument' and any(x.type == 'out' for x in c.children) and
                   any(x.type == 'declaration_expression' and (kind := x.child_by_field_name('type')) and
                       kind.type == 'implicit_type' for x in c.named_children) for c in args.named_children):
            return False
        reference = bindings.source_out_receiver_reference(receiver, name, method, owner, raw, codec, aliases or {})
        return bool(reference and '<' in reference[1])

    def out_declaration_value(operand):
        declaration = operand.child_by_field_name('type')
        variable = operand.child_by_field_name('name')
        if not declaration or not variable or variable.type != 'identifier':
            return None
        if declaration.type != 'implicit_type':
            return value_type(declaration, raw, codec, bindings, owner, method, aliases)
        if inferred_out and inferred_out[0] == operand.id:
            return inferred_out[1]
        if inferred_out is None and bindings and owner:
            return bindings.inferred_out_value(invocation, operand, method, owner, raw, codec, aliases)
        return None

    def exact_external_nominal(node):
        if (not bindings or not owner or not node or node.type not in (
                'identifier', 'member_access_expression', 'element_access_expression')):
            return None
        reference = bindings.external_expression_reference(node, method, owner, raw, codec, aliases or {})
        if reference and reference[1].startswith('external::'):
            name = reference[1][10:]
            if name not in bindings.types and bindings.external_types.get(name, (None,))[0] in ('class', 'struct', 'interface'):
                return '@' + reference[1]
        return None

    def scalar_extension_result(node):
        if not extension_context or not bindings or not owner:
            return None
        from csharp_extension_binding import primitive_receiver, PRIMITIVES
        extensions, namespaces = extension_context
        function = node.child_by_field_name('function')
        member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        if not member or member.type != 'identifier' or not namespaces:
            return None
        if text(member, raw, codec).removeprefix('@') not in extensions.methods:
            return None
        result = primitive_receiver(node, method, owner, raw, codec, bindings, aliases, extension_context)
        return result if result in PRIMITIVES else None

    if literal_only:
        if labelled_scope and bindings and owner and not contextual_pair and inferred_out is None and extension_context is None:
            labelled = labelled_loop_list_arguments(invocation, method, raw, codec, bindings, owner, aliases, blocks)
            if labelled is not None:
                return labelled
        if bindings and owner and not contextual_pair and inferred_out is None and extension_context is None:
            pair = scoped_ilist_source_string_pair(invocation, method, raw, codec, bindings, owner, aliases)
            if pair is not None:
                return pair
        from csharp_extension_binding import captured_index_type
        args = invocation.child_by_field_name('arguments') if invocation.type == 'invocation_expression' else None
        function = invocation.child_by_field_name('function') if args else None
        if function and function.type == 'member_access_expression':
            function = function.child_by_field_name('name')
        generic_types = None
        if function and function.type == 'generic_name' and bindings and owner and not contextual_pair:
            items = next((c for c in function.named_children if c.type == 'type_argument_list'), None)
            generic_types = [value_type(c, raw, codec, bindings, owner, method, aliases)
                             for c in items.named_children if c.type != 'comment'] if items else []
            if not generic_types or not all(generic_types):
                return None
        if (generic_types and not contextual_pair and args and invocation.type == 'invocation_expression' and
                invocation.parent.type == 'foreach_statement' and
                invocation.parent.child_by_field_name('right') == invocation):
            # The collection expression runs before the foreach variable
            # enters scope. Retain a vector of independently proved outer
            # parameter and static source scalar operands for an explicit
            # generic instance call. No loop-body/capture or var guessing.
            called = invocation.child_by_field_name('function')
            instance = called.child_by_field_name('expression') if called and called.type == 'member_access_expression' else None
            type_node = instance.child_by_field_name('type') if instance and instance.type == 'object_creation_expression' else None
            created = value_type(type_node, raw, codec, bindings, owner, method, aliases)
            if (created and not instance.has_error and all(value.startswith('@global::') and
                    not any(c in value for c in ('!', '~', '?', '<', '[', chr(96))) and
                    bindings.resolve(('', value[1:])) in bindings.classes for value in [created, *generic_types])):
                rows = [c for c in args.named_children if c.type != 'comment']
                values, roles = [], set()
                for row in rows:
                    operands = [c for c in row.children if c.type != 'comment']
                    if row.type != 'argument' or len(operands) != 1:
                        break
                    operand = operands[0]
                    if operand.type == 'identifier':
                        spelling = text(operand, raw, codec).removeprefix('@')
                        declaration = next((p for p in parameters.named_children if p.type == 'parameter' and
                                            (n := p.child_by_field_name('name')) and text(n, raw, codec).removeprefix('@') == spelling),
                                           None) if parameters else None
                        if not declaration or any(c.type == 'modifier' for c in declaration.named_children):
                            break
                        kind = parameter_types.get(spelling)
                        root = bindings.receiver(operand, method, owner, raw, codec, aliases or {})
                        ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
                        if kind not in SCALAR_TYPES | {'object'} or not ref or ref[1] != '#' + kind:
                            break
                        roles.add('parameter')
                    elif operand.type == 'member_access_expression':
                        kind = bindings.static_source_member_value(operand, method, owner, raw, codec, aliases or {})
                        if kind not in SCALAR_TYPES | {'object'}:
                            break
                        roles.add('static')
                    else:
                        break
                    values.append(kind)
                else:
                    if roles == {'parameter', 'static'}:
                        return ScalarArguments(values, [None] * len(values), generic_types)
        if generic_types and not contextual_pair and args and invocation.type == 'invocation_expression':
            # A named explicitly created nominal argument is independent of
            # loop locals, as are the explicit receiver and method type slots.
            # Preserve the name for complete optional/overload applicability;
            # do not turn unknown captured arguments into generic candidates.
            called = invocation.child_by_field_name('function')
            instance = called.child_by_field_name('expression') if called and called.type == 'member_access_expression' else None
            rows = [c for c in args.named_children if c.type != 'comment']
            row = rows[0] if len(rows) == 1 and rows[0].type == 'argument' else None
            name = row.child_by_field_name('name') if row else None
            operands = [c for c in row.named_children if c != name and c.type != 'comment'] if row else []
            if (instance and instance.type == 'object_creation_expression' and not instance.has_error and
                    name and len(operands) == 1 and operands[0].type == 'object_creation_expression' and
                    not operands[0].has_error and not any(c.type in ('ref', 'out', 'in') for c in row.children)):
                def closed_source_type(node):
                    value = value_type(node.child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)
                    if (value and value.startswith('@global::') and not any(c in value for c in ('!', '~', '?', '<', chr(96))) and
                            bindings.resolve(('', value[1:])) in bindings.classes):
                        return value
                    return None
                if (closed_source_type(instance) and closed_source_type(operands[0]) and
                        all(value.startswith('@global::') and not any(c in value for c in ('!', '~', '?', '<', chr(96))) and
                            bindings.resolve(('', value[1:])) in bindings.classes for value in generic_types)):
                    return positional_literal_arguments(invocation, raw, codec, type_arguments=generic_types,
                                                        typed_value=closed_source_type, allow_named=True)
        has_out = bool(bindings and owner and not contextual_pair and args and any(
            c.type == 'argument' and any(x.type == 'out' for x in c.children) for c in args.named_children))
        has_ref = bool(bindings and owner and not contextual_pair and args and any(
            c.type == 'argument' and any(x.type == 'ref' for x in c.children) for c in args.named_children))
        def scoped_ref_identifier(node):
            # A by-ref argument requires identity, not a widening conversion.
            # Only a declared local/parameter with a proved primitive or
            # exact closed source-class slot participates through this path.
            from csharp_receiver_binding import scope_shadows
            spelling = text(node, raw, codec).removeprefix('@')
            current = node.parent
            while current and current != method:
                if current.type == 'foreach_statement':
                    variable = current.child_by_field_name('left')
                    if not variable or variable.type != 'identifier' or text(variable, raw, codec).removeprefix('@') == spelling:
                        return None
                if current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                        current, spelling, raw, codec) is not False:
                    return None
                current = current.parent
            declared_kind, declared_local = None, None
            for block in blocks:
                entry = bindings.local_declarations(block, raw, codec).get(spelling)
                if entry:
                    statement = entry[0]
                    declared_kind = entry[1].child_by_field_name('type')
                    declared_local = entry
                    if statement.end_byte > node.start_byte or any(c.type == 'modifier' for c in statement.named_children):
                        return None
                    if spelling in switch_names:
                        scope = block.parent
                        while scope and scope != method and scope.type != 'switch_statement':
                            scope = scope.parent
                        if not scope or scope.type != 'switch_statement':
                            return None
                    break
            else:
                if spelling in switch_names:
                    # A direct initialized mutable scalar declaration in
                    # the same case section is visible in its nested loops.
                    # Never borrow a sibling case or an opaque pattern.
                    if len(switch_sections) != 1:
                        return None
                    section = switch_sections[0]
                    entry = bindings.local_declarations(section, raw, codec).get(spelling)
                    if not entry or section.has_error or not section.parent or section.parent.type != 'switch_body':
                        return None
                    statement, declaration, variables, variable = entry
                    kind = declaration.child_by_field_name('type')
                    var_name = variable.child_by_field_name('name')
                    if (statement.end_byte > node.start_byte or len(variables) != 1 or not kind or
                            kind.type == 'implicit_type' or
                            not any(c != var_name and c.type != 'comment' for c in variable.named_children) or
                            any(c.type not in ('variable_declaration',';', 'comment') for c in statement.children)):
                        return None
                    for sibling in section.parent.named_children:
                        if sibling.type != 'switch_section':
                            continue
                        for child in sibling.named_children:
                            if child == statement:
                                continue
                            names = local_names(child, raw, codec)
                            if names is None or spelling in names:
                                return None
                    actual = value_type(kind, raw, codec, bindings, owner, method, aliases)
                    root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
                    reference = root[1] if root and root[0] == 'type' else None
                    if actual not in SCALAR_TYPES | {'object'} or not reference or reference[1] != '#' + actual:
                        return None
                    return actual
                declared_parameter = next((p for p in parameters.named_children if p.type == 'parameter' and
                                           (name := p.child_by_field_name('name')) and
                                           text(name, raw, codec).removeprefix('@') == spelling), None) if parameters else None
                if not declared_parameter or any(c.type == 'modifier' and text(c, raw, codec) in ('in', 'readonly')
                                                for c in declared_parameter.named_children):
                    return None
                declared_kind = declared_parameter.child_by_field_name('type')
            root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
            reference = root[1] if root and root[0] == 'type' else None
            if reference and reference[1].startswith('#') and reference[1][1:] in SCALAR_TYPES | {'object'}:
                return reference[1][1:]
            if declared_kind and declared_kind.type != 'implicit_type' and reference:
                actual = value_type(declared_kind, raw, codec, bindings, owner, method, aliases)
                target = bindings.resolve(reference)
                # Ref identity also holds for an explicitly declared, mutable
                # local of an exact nongeneric CLR class. The lexical scan
                # above proves the declaration, not a field/iteration value;
                # no class conversion is allowed for a ref operand.
                if (actual and actual.startswith('@external::') and
                        not any(c in actual for c in ('<', '!', '~', '?', '[', chr(96))) and
                        reference[1] == actual[1:] and actual[11:] not in bindings.types and
                        bindings.external_types.get(actual[11:], (None,))[0] == 'class' and
                        declared_local):
                    statement, declaration, variables, variable = declared_local
                    name = variable.child_by_field_name('name')
                    if (statement.parent in blocks and len(variables) == 1 and
                            any(c != name and c.type != 'comment' for c in variable.named_children) and
                            all(c.type in ('variable_declaration', ';', 'comment') for c in statement.children)):
                        return actual
                if (actual and actual.startswith('@global::') and not any(c in actual for c in ('<', '!', '~', '?', chr(96))) and
                        target in bindings.classes and not bindings.type_parameters.get(target) and
                        bindings.resolve((owner, actual[1:])) == target):
                    return actual
            return None
        def scoped_out_identifier(node):
            root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
            reference = root[1] if root and root[0] == 'type' else None
            if reference and reference[1].startswith('#') and reference[1][1:] in SCALAR_TYPES | {'object'}:
                return reference[1][1:]
            target = bindings.resolve(reference)
            if target:
                if reference[1].startswith('global::'):
                    return '@' + reference[1]
                if not bindings.type_parameters.get(target):
                    return '@global::' + target.replace('+', '.')
            if reference and reference[1].startswith('external::') and reference[1][10:] in bindings.external_types:
                return '@' + reference[1]
            return None
        def scoped_value(node):
            # A declared scalar local/parameter already passed receiver
            # scope validation. Extend only the out-declaration call path.
            if (has_out or has_ref) and node.type == 'identifier':
                root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
                reference = bindings.receiver_reference(root, owner) if root and root[0] in ('type', 'iteration') else None
                if reference and reference[1].startswith('#'):
                    scalar = reference[1][1:]
                    if scalar in SCALAR_TYPES | {'object'}:
                        return scalar
                if has_ref:
                    from csharp_extension_binding import primitive_receiver
                    scalar = primitive_receiver(node, method, owner, raw, codec, bindings, aliases or {})
                    if scalar in SCALAR_TYPES | {'object'}:
                        return scalar
            kind = captured_index_type(node, method, owner, raw, codec, bindings, aliases or {})
            if kind:
                return kind
            if has_out and node.type == 'member_access_expression':
                value = bindings.linq_source_member_value(node, method, owner, raw, codec, aliases or {})
                if value in SCALAR_TYPES | {'object'}:
                    return value
                instance, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
                if instance and member and member.type == 'identifier':
                    root = bindings.receiver(instance, method, owner, raw, codec, aliases or {})
                    if root and root[0] == 'iteration':
                        element = bindings.receiver_reference(root, owner)
                        target = bindings.resolve(element)
                        spelling = text(member, raw, codec).removeprefix('@')
                        value = (bindings.scalar_member(target, spelling, owner, False, element) if target
                                 else bindings.external_member(element, spelling))
                        if value in SCALAR_TYPES | {'object'}:
                            return value
                reference = bindings.external_expression_reference(node, method, owner, raw, codec, aliases or {})
                if reference and reference[1].startswith('#') and reference[1][1:] in SCALAR_TYPES | {'object'}:
                    return reference[1][1:]
            # A source enum constant is independent of loop variables only
            # when its qualifier is proved not to be a shadowed value.
            enum = bindings.source_enum_key_reference(node, method, owner, raw, codec, aliases or {})
            return '@' + enum if enum else None
        def explicit_value(node):
            if node.has_error:
                return None
            return value_type(node.child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)

        # A named argument already requires full signature applicability.
        # In a loop with exact literal/new/cast operands and independently
        # proved getters we can retain its name, not discard the signature.
        named = bool(bindings and owner and not contextual_pair and args and not has_out and
                     not generic_types and any(c.type == 'argument' and c.child_by_field_name('name')
                                               for c in args.named_children))
        def scoped_external_enum(node):
            if node.type != 'member_access_expression':
                return None
            qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
            if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
                return None
            from csharp_receiver_binding import anonymous_shadows
            spelling = text(qualifier, raw, codec).removeprefix('@')
            names, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
            if (names is None or scoped is None or spelling in names or spelling in scoped or
                    bindings.receiver(qualifier, method, owner, raw, codec, aliases or {}) or
                    not bindings.unshadowed_qualifier(owner, spelling, require_type_name=False)):
                return None
            reference = bindings.reference(qualifier, owner, method, raw, codec, aliases or {})
            kind = '@' + reference[1] if reference else None
            name = text(member, raw, codec).removeprefix('@')
            if kind and external_enum(kind, bindings) and name != 'value__' and name in bindings.external_types[kind[11:]][2]:
                return kind
            return None

        def scoped_named_value(node):
            value = (scoped_value(node) or bindings.static_external_argument_value(
                node, method, owner, raw, codec, aliases or {}) or scoped_external_enum(node))
            if value or node.type != 'identifier':
                return value
            # A named argument to a proved external nominal receiver still
            # participates in exact signature applicability. Its independent
            # lexical declaration can prove a nominal value, even in a loop.
            called = invocation.child_by_field_name('function')
            instance = called.child_by_field_name('expression') if called and called.type == 'member_access_expression' else None
            if not instance or instance.type != 'identifier':
                return None
            if exact_external_nominal(instance):
                return exact_external_nominal(node)
            return None

        # A single ordinary positional argument can carry an exact source
        # nominal type through using/loop scopes. Preserve the independent
        # external nominal and out/ref fallback proofs below.
        ordinary = [c for c in args.named_children if c.type != 'comment'] if args else []
        source_single = bool(bindings and owner and not contextual_pair and not generic_types and
                             not named and not has_out and not has_ref and invocation.type == 'invocation_expression' and
                             len(ordinary) == 1 and ordinary[0].type == 'argument' and
                             not ordinary[0].child_by_field_name('name'))
        def exact_source(value):
            if (value and value.startswith('@global::') and not any(c in value for c in ('!', '~', '?')) and
                    bindings.resolve(('', value[1:])) in bindings.classes):
                return value
            return None

        def scoped_source_value(node):
            if node.type == 'this' and not static_scope(method, raw, codec) and chr(96) not in owner:
                return exact_source('@global::' + owner.replace('+', '.'))
            value = scoped_out_identifier(node) if node.type == 'identifier' else bindings.linq_source_member_value(
                node, method, owner, raw, codec, aliases or {})
            if nominal_context and value in SCALAR_TYPES | {'object'}:
                return value
            source = exact_source(value)
            if source:
                return source
            # A declared string collection field/getter keeps its exact
            # closed CLR type through loop scopes. Do not infer a generic
            # collection from spelling or from the lossy [] receiver form.
            collection = bindings.linq_source_member_value(node, method, owner, raw, codec, aliases or {})
            if bindings.string_collection_enumerable(collection):
                return collection
            return scoped_value(node)

        def scoped_source_creation(node):
            return exact_source(explicit_value(node))

        coalesce_call = bool(bindings and owner and not contextual_pair and not generic_types and not named and
                             not has_out and not has_ref and any(
            len(row.named_children) == 1 and coalesce_throw_left(row.named_children[0], raw, codec)
            for row in ordinary if row.type == 'argument'))
        def scoped_coalesce_value(node):
            value = scoped_value(node)
            if value:
                return value
            if node.type == 'identifier':
                root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
                reference = root[1] if root and root[0] == 'type' else None
                if reference and reference[1].startswith('#') and reference[1][1:] in SCALAR_TYPES | {'object'}:
                    return reference[1][1:]
            value = bindings.linq_source_member_value(node, method, owner, raw, codec, aliases or {})
            return value if value in SCALAR_TYPES | {'object'} else None

        values = positional_literal_arguments(invocation, raw, codec,
                                           scoped_named_value if named else scoped_coalesce_value if coalesce_call else
                                           scoped_source_value if source_single else scoped_value
                                           if bindings and owner and not contextual_pair else None,
                                           out_value=out_declaration_value if has_out else None,
                                           type_arguments=generic_types,
                                           typed_value=explicit_value if generic_types or named else
                                           scoped_source_creation if source_single else None,
                                           allow_named=named,
                                           allow_coalesce_throw=coalesce_call,
                                           invocation_value=(lambda node: bindings.source_instance_nominal_result(
                                               node, method, owner, raw, codec, aliases or {}) or scalar_extension_result(node))
                                           if source_single else scalar_extension_result if extension_context else None,
                                           out_identifier=scoped_out_identifier if has_out else None,
                                           ref_identifier=scoped_ref_identifier if has_ref else None,
                                           allow_tuple=has_out and any(c.type == 'argument' and
                                               any(x.type == 'tuple_expression' for x in c.named_children)
                                               for c in args.named_children) and exact_tuple_out_call(
                                                   args, invocation.child_by_field_name('function')))
        if values is not None or not args or not bindings or not owner or contextual_pair or has_out or has_ref or generic_types or named:
            return values
        # Recover only calls with a proved first external nominal argument.
        # This keeps the loop's conservative literal-only fallback for
        # unknown locals and scalar-only overload groups.
        rows = [c for c in args.named_children if c.type != 'comment']
        first = rows[0] if rows else None
        operands = [c for c in first.children if c.type != 'comment'] if first else []
        operand = operands[0] if len(operands) == 1 and operands[0].is_named else None
        # typeof(T) has the exact CLR System.Type result independently
        # of the generic operand. In a loop, recover only a positional
        # vector of explicitly proved external nominal identifiers after it.
        if operand and operand.type == 'typeof_expression':
            kind = operand.child_by_field_name('type')
            parameters = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
            slots = {text(name, raw, codec).removeprefix('@') for p in parameters.named_children
                     if (name := p.child_by_field_name('name'))} if parameters else set()
            if not kind or kind.type != 'identifier' or text(kind, raw, codec).removeprefix('@') not in slots:
                return None
            nominal = type_indexer_operand(operand, method, owner, raw, codec, bindings, aliases or {})
            if not nominal:
                return None
            values = [nominal]
            for row in rows[1:]:
                parts = [c for c in row.children if c.type != 'comment'] if row.type == 'argument' else []
                if len(parts) != 1 or parts[0].type != 'identifier':
                    return None
                value = exact_external_nominal(parts[0])
                if not value:
                    # An enclosing positive pattern declaration and a typed
                    # foreach variable each carry their lexical type proof.
                    kind = bindings.positive_pattern_kind(parts[0], method, raw, codec)
                    if kind:
                        value = value_type(kind, raw, codec, bindings, owner, method, aliases)
                    else:
                        root = bindings.receiver(parts[0], method, owner, raw, codec, aliases or {})
                        reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
                        if reference and reference[1].startswith('external::'):
                            value = '@' + reference[1]
                if (not value or not value.startswith('@external::') or
                        value[11:] in bindings.types or
                        bindings.external_types.get(value[11:], (None,))[0] != 'class'):
                    return None
                values.append(value)
            return ScalarArguments(values, [None] * len(values)) if len(values) > 1 else None
        nominal = exact_external_nominal(operand)
        if not nominal:
            return None

        def external_scoped_value(node):
            if node == operand:
                return nominal
            if node.type == 'identifier':
                root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
                reference = root[1] if root and root[0] == 'type' else None
                if reference and reference[1].startswith('#') and reference[1][1:] in SCALAR_TYPES | {'object'}:
                    return reference[1][1:]
            return scoped_value(node) or exact_external_nominal(node)

        return positional_literal_arguments(invocation, raw, codec, external_scoped_value, allow_element=True)
    if bindings is None:
        bindings = ReceiverBindings(())

    def switch_params_array(node, argument):
        # A direct typed vector local is known in its own case, not in a
        # sibling case. Restrict the new proof to a final positional argument
        # of an explicitly generic qualified call; normal overload selection
        # still checks the formal array and all competitors.
        if (not owner or len(switch_sections) != 1 or node.type != 'identifier' or
                argument.type != 'argument' or argument.parent is None or
                invocation.type != 'invocation_expression'):
            return None
        function = invocation.child_by_field_name('function')
        member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        arguments = invocation.child_by_field_name('arguments')
        items = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
        if (not member or member.type != 'generic_name' or len(items) < 2 or items[-1] != argument or
                any(c.type != 'argument' or c.child_by_field_name('name') or
                    any(x.type in ('ref', 'out', 'in') for x in c.children) for c in items)):
            return None
        spelling = text(node, raw, codec).removeprefix('@')
        section = switch_sections[0]
        if (spelling not in switch_names or spelling in parameter_names or section.has_error or
                any(spelling in bindings.local_declarations(block, raw, codec) for block in blocks)):
            return None
        entry = bindings.local_declarations(section, raw, codec).get(spelling)
        if not entry:
            return None
        statement, declaration, variables, variable = entry
        kind = declaration.child_by_field_name('type')
        name = variable.child_by_field_name('name')
        if (not kind or kind.type != 'array_type' or len(variables) != 1 or
                statement.end_byte > invocation.start_byte or
                any(c.type not in ('variable_declaration', ';') for c in statement.children) or
                not any(c != name and c.type != 'comment' for c in variable.named_children)):
            return None
        # Opaque scopes or additional same-name declarations anywhere in the
        # switch cannot borrow the case-local proof.
        if not section.parent or section.parent.type != 'switch_body':
            return None
        for sibling in section.parent.named_children:
            if sibling.type != 'switch_section':
                continue
            for child in sibling.named_children:
                if child == statement:
                    continue
                names = local_names(child, raw, codec)
                if names is None or spelling in names:
                    return None
        value = value_type(kind, raw, codec, bindings, owner, method, aliases)
        if (not value or not value.startswith('@external::') or not value.endswith('[]') or
                any(c in value[:-2] for c in ('[', '<', '!', '?', '~', chr(96)))):
            return None
        element = value[11:-2]
        if element in bindings.types or bindings.external_types.get(element, (None,))[0] != 'class':
            return None
        root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
        return value if root and root[0] == 'type' and root[1][1] == value[1:] else None

    def identifier_type(spelling, use=None):
        if contextual_pair and spelling == contextual_pair[1]:
            return None
        for block in blocks:
            entry = bindings.local_declarations(block, raw, codec).get(spelling)
            if not entry:
                continue
            statement, declaration, _, _ = entry
            kind = declaration.named_children[0]
            value = value_type(kind, raw, codec, bindings, owner, method, aliases)
            if kind.type == 'implicit_type':
                variable = entry[3]
                variable_name = variable.child_by_field_name('name')
                initializer = next((c for c in variable.named_children if c != variable_name and c.type != 'comment'), None)
                if initializer and initializer.type in ('object_creation_expression', 'cast_expression'):
                    value = value_type(initializer.child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)
                elif (use is not None and owner and initializer and initializer.type == 'identifier' and
                        len(entry[2]) == 1 and statement.end_byte <= use.start_byte):
                    # Receiver inference already proves implicit source aliases at
                    # their own lexical use. Preserve the exact closed class
                    # identity as an argument, not the initializer's runtime value.
                    root = bindings.receiver(use, method, owner, raw, codec, aliases or {})
                    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
                    target = bindings.resolve(reference) if reference else None
                    if (target in bindings.classes and reference[1].startswith('global::') and
                            not any(c in reference[1] for c in ('<', '!', '~', '?', '[')) and chr(96) not in target):
                        value = '@global::' + target.replace('+', '.')
            supported = (value and all(c.type in ('variable_declaration', ';') for c in statement.children) and
                         statement.end_byte <= invocation.start_byte)
            return value if supported else None
        if spelling in switch_names:
            return None
        if spelling in parameter_names:
            return parameter_types.get(spelling)
        if spelling == 'value' and setter_value:
            return value_type(method.child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)
        if owner and method.type == 'local_function_statement':
            return captured_tuple_argument_type(spelling, method, owner, raw, codec, bindings, aliases)
        if not owner or method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration', 'indexer_declaration'):
            return None
        return bindings.scalar_member(owner, spelling, owner, True if static_scope(method, raw, codec) else None)

    def exact_external_scalar(node):
        chain = bindings.external_expression_reference(node, method, owner, raw, codec, aliases or {})
        if chain and chain[1].startswith('#') and chain[1][1:] in SCALAR_TYPES | {'object'}:
            return chain[1][1:]
        return None

    def declared_parameter_array_length(node):
        # A direct declared vector parameter and the CLR Array getter
        # establish Int32 independent of its element type or runtime value.
        if (not owner or not bindings or contextual_pair or node.type != 'member_access_expression' or
                method.type not in ('method_declaration', 'constructor_declaration') or node.has_error):
            return None
        instance, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not instance or instance.type != 'identifier' or not member or member.type != 'identifier' or text(
                member, raw, codec).removeprefix('@') != 'Length':
            return None
        spelling = text(instance, raw, codec).removeprefix('@')
        declarations = [p for p in parameters.named_children if p.type == 'parameter' and
                        (n := p.child_by_field_name('name')) and text(n, raw, codec).removeprefix('@') == spelling] if parameters else []
        declared = declarations[0].child_by_field_name('type') if len(declarations) == 1 else None
        rank = declared.child_by_field_name('rank') if declared and declared.type == 'array_type' else None
        value = parameter_types.get(spelling)
        info = bindings.external_types.get('System.Array', ())
        if (rank and text(rank, raw, codec) == '[]' and value and value.endswith('[]') and
                '[' not in value[:-2] and not any(c.type == 'modifier' for c in declarations[0].named_children) and
                identifier_type(spelling, instance) == value and
                spelling not in switch_names and not any(spelling in bindings.local_declarations(b, raw, codec) for b in blocks) and
                info and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                'System.Array' not in bindings.types and 'Length' in info[2] and len(info) > 4 and
                isinstance(info[4], dict) and info[4].get('Length') == 'int'):
            return 'int'
        return None

    def expression(node):
        while node.type == 'parenthesized_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            if len(children) != 1:
                return None
            node = children[0]
        if node.type == 'cast_expression':
            return value_type(node.child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)
        if node.type == 'typeof_expression':
            # The operand may be an open/generic type, but the expression's
            # type is always the compiler's System.Type. Require the exact
            # external nominal metadata before participating in overloads.
            return ('@external::System.Type' if not node.has_error and node.child_by_field_name('type') and
                    bindings.external_types.get('System.Type', (None,))[0] == 'class' else None)
        spelling = text(node, raw, codec)
        if node.type in ('object_creation_expression', 'array_creation_expression'):
            return value_type(node.child_by_field_name('type'), raw, codec, bindings, owner, method, aliases)
        if node.type == 'implicit_array_creation_expression':
            return homogeneous_implicit_array(node, expression)
        if node.type == 'invocation_expression' and owner:
            if (contained := bindings.hashset_contains_result(node, method, owner, raw, codec, aliases or {})):
                return contained
            # A direct constructor-initializer parameter.GetType() has
            # exact System.Type result only through the existing CLR/source
            # inheritance and complete member-absence proof.
            if invocation.type == 'constructor_initializer' and not contextual_pair:
                function = node.child_by_field_name('function')
                receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
                member = function.child_by_field_name('name') if receiver else None
                if (receiver and receiver.type == 'identifier' and member and member.type == 'identifier' and
                        text(member, raw, codec).removeprefix('@') == 'GetType' and
                        text(receiver, raw, codec).removeprefix('@') in parameter_types):
                    kind = type_indexer_operand(node, method, owner, raw, codec, bindings, aliases or {})
                    if kind:
                        return kind
            # An ordinary parameterless String.Trim has exact static
            # string result, including as a nested concatenation operand.
            # Require the receiver's lexical declaration and the complete
            # known CLR overload group; do not infer a method by spelling.
            function = node.child_by_field_name('function')
            member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
            if (not contextual_pair and member and member.type == 'identifier' and
                    text(member, raw, codec).removeprefix('@') == 'Trim' and not node.has_error):
                instance = function.child_by_field_name('expression')
                arguments = node.child_by_field_name('arguments')
                if (instance and instance.type == 'identifier' and arguments and
                        not any(c.type != 'comment' for c in arguments.named_children) and
                        identifier_type(text(instance, raw, codec).removeprefix('@')) == 'string'):
                    root = bindings.receiver(instance, method, owner, raw, codec, aliases or {})
                    reference = root[1] if root and root[0] == 'type' else None
                    if reference and reference[1] == '#string':
                        info = bindings.external_types.get('System.String', ())
                        obj = bindings.external_types.get('System.Object', ())
                        proof = info[11].get('Trim') if len(info) > 11 and isinstance(info[11], dict) else None
                        if (info and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                                'Trim' in info[2] and obj and obj[0] == 'class' and not obj[1] and
                                'Trim' not in obj[2] and 'System.String' not in bindings.types and
                                'System.Object' not in bindings.types and isinstance(proof, (tuple, list)) and
                                len(proof) == 2 and proof[0] == 'string' and isinstance(proof[1], (tuple, list)) and
                                all(isinstance(row, (tuple, list)) and all(type(value) is str for value in row)
                                    for row in proof[1])):
                            signatures = [tuple(row) for row in proof[1]]
                            if (len(signatures) == len(set(signatures)) and set(signatures) in (
                                    {(), ('char[]',)}, {(), ('char',), ('char[]',)})):
                                return 'string'
            if (not contextual_pair and member and member.type == 'identifier' and
                    text(member, raw, codec).removeprefix('@') == 'ToString' and not node.has_error):
                instance = function.child_by_field_name('expression')
                arguments = node.child_by_field_name('arguments')
                if instance and instance.type == 'member_access_expression' and arguments:
                    # Exact CLR DateTime.ToString(string) result in an
                    # ordinary source call argument. A source getter's
                    # declared value type and full CLI overload inventory
                    # prove the string result, not the ToString spelling.
                    rows = [c for c in arguments.named_children if c.type != 'comment']
                    operands = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
                    if (len(operands) == 1 and operands[0].type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal') and
                            not text(operands[0], raw, codec).lower().endswith('u8') and
                            bindings.linq_source_member_value(instance, method, owner, raw, codec, aliases or {}) ==
                            '@external::System.DateTime'):
                        info = bindings.external_types.get('System.DateTime', ())
                        value_type_info = bindings.external_types.get('System.ValueType', ())
                        obj = bindings.external_types.get('System.Object', ())
                        provider = '@external::System.IFormatProvider'
                        proof = info[11].get('ToString') if len(info) > 11 and isinstance(info[11], dict) else None
                        if (info and info[0] == 'struct' and info[1][:1] == ('System.ValueType',) and
                                'ToString' in info[2] and value_type_info and value_type_info[0] == 'class' and
                                value_type_info[1][:1] == ('System.Object',) and obj and obj[0] == 'class' and not obj[1] and
                                bindings.external_types.get(provider[11:], (None,))[0] == 'interface' and
                                not {'System.DateTime', 'System.ValueType', 'System.Object', provider[11:]} & bindings.types and
                                isinstance(proof, (tuple, list)) and len(proof) == 2 and proof[0] == 'string' and
                                isinstance(proof[1], (tuple, list)) and len(proof[1]) == 4 and
                                all(isinstance(row, (tuple, list)) and all(type(v) is str for v in row) for row in proof[1]) and
                                {tuple(row) for row in proof[1]} == {(), ('string',), (provider,), ('string', provider)} and
                                bindings.external_scalar_method_result((owner, 'external::System.DateTime'), 'ToString', ['string']) == 'string'):
                            return 'string'
                if instance and arguments and not any(c.type != 'comment' for c in arguments.named_children):
                    # Preserve the exact Object/String instance overload in
                    # argument position as well as extension-receiver position.
                    # A source type's similarly named method is not evidence.
                    value = expression(instance)
                    nominal = {'object': 'System.Object', 'string': 'System.String'}.get(value)
                    if nominal and bindings.external_scalar_method_result(
                            (owner, 'external::' + nominal), 'ToString', []) == 'string':
                        return 'string'
            if bindings.simple_nameof_operand(node, method, owner, raw, codec) is not None:
                return 'string'
            receiver = bindings.receiver(node, method, owner, raw, codec, aliases or {})
            reference = bindings.receiver_reference(receiver, owner) if receiver else None
            if reference and reference[1].startswith('#'):
                kind = reference[1][1:]
                return kind if kind in SCALAR_TYPES or kind == 'object' else None
            # The existing declaration/overload proof can determine a
            # typed source instance call's scalar result, even when nested
            # as another call's argument. Its argument walk is strictly
            # into child expressions.
            return (bindings.static_source_scalar_result(node, method, owner, raw, codec, aliases or {}) or
                    bindings.source_instance_scalar_result(node, method, owner, raw, codec, aliases or {}) or
                    bindings.source_instance_nominal_result(node, method, owner, raw, codec, aliases or {}) or
                    bindings.closed_list_array_value(node, method, owner, raw, codec, aliases or {}) or
                    scalar_extension_result(node))
        if node.type == 'element_access_expression':
            from csharp_extension_binding import string_indexer_type
            scalar = string_indexer_type(node, expression)
            if scalar or not owner:
                return scalar
            # Reuse the verified concrete CLR Dictionary VAR signature for
            # an exact source-enum operand. Its scalar value may be another
            # indexer operand; do not infer from a lossy [key] receiver.
            dictionary = bindings.source_enum_dictionary_local_reference(node, method, owner, raw, codec, aliases or {}, scalar=True)
            if dictionary:
                return dictionary[1][1:]
            reference = bindings.source_indexer_result_reference(node, method, owner, raw, codec, aliases or {})
            if not reference or '!' in reference[1]:
                return exact_external_nominal(node)
            kind = reference[1]
            if kind.startswith('#') and kind[1:] in SCALAR_TYPES | {'object'}:
                return kind[1:]
            target = bindings.resolve(reference)
            if target and bindings.kinds.get(target) in ('class', 'record', 'interface', 'struct', 'enum'):
                return '@' + (kind if kind.startswith('global::') else 'global::' + target.replace('+', '.'))
            return exact_external_nominal(node)
        if node.type == 'conditional_access_expression' and owner:
            from csharp_extension_binding import conditional_to_string_type
            return conditional_to_string_type(node, method, owner, raw, codec, bindings, aliases or {}, None)
        if node.type == 'null_literal':
            return 'null'
        if node.type == 'this' and owner and chr(96) not in owner and not static_scope(method, raw, codec):
            return '@global::' + owner.replace('+', '.')
        if node.type == 'interpolated_string_expression':
            return InterpolatedStringValue('string')
        if node.type == 'prefix_unary_expression' and node.children[0].type == '!':
            values = [c for c in node.named_children if c.type != 'comment']
            return 'bool' if len(values) == 1 and expression(values[0]) == 'bool' else None
        if node.type == 'conditional_expression':
            condition, left, right = (node.child_by_field_name(field) for field in ('condition', 'consequence', 'alternative'))
            if not condition or not left or not right:
                return None
            condition_type = expression(condition)
            if condition_type != 'bool':
                # Built-in null comparison for exact object/string types;
                # do not infer a user-defined comparison's result.
                operator = condition.child_by_field_name('operator') if condition.type == 'binary_expression' else None
                a, b = (condition.child_by_field_name(field) for field in ('left', 'right'))
                if not operator or not a or not b:
                    return None
                left_type, right_type = expression(a), expression(b)
                exact_int_comparison = (operator.type in ('<', '>', '<=', '>=', '==', '!=') and
                                        left_type == right_type == 'int')
                # Both operands have exact System.String static type.
                # Equality/inequality on sealed string returns bool; no
                # unknown or user-defined operator needs to be inferred.
                exact_string_comparison = (operator.type in ('==', '!=') and
                                           left_type == right_type == 'string')
                exact_enum_comparison = (operator.type in ('==', '!=') and
                    left_type == right_type and known_enum(left_type, bindings))
                exact_null_comparison = (operator.type in ('==', '!=') and (
                        a.type == 'null_literal' and expression(b) in ('string', 'object') or
                        b.type == 'null_literal' and expression(a) in ('string', 'object')))
                if not (exact_int_comparison or exact_string_comparison or exact_enum_comparison or exact_null_comparison):
                    return None
            a, b = expression(left), expression(right)
            # Exact scalar reference branch and null, or identical branch
            # types. Avoid target-typed conditional or unknown conversions.
            if a == b and a in SCALAR_TYPES | {'object'}:
                return scalar_string_result(a, b) if a == 'string' else a
            if a == 'null' and b in ('string', 'object'):
                return b
            if b == 'null' and a in ('string', 'object'):
                return a
            return None
        if node.type == 'binary_expression':
            operator = node.child_by_field_name('operator')
            if not operator:
                return None
            operation = text(operator, raw, codec)
            if operation == '??':
                left = expression(node.child_by_field_name('left'))
                if coalesce_throw_left(node, raw, codec):
                    return left if left in ('string', 'object') else None
                right = expression(node.child_by_field_name('right'))
                if left == right and left in ('string', 'object'):
                    return scalar_string_result(left, right) if left == 'string' else left
                return None
            if operation == '|':
                left, right = expression(node.child_by_field_name('left')), expression(node.child_by_field_name('right'))
                return left if left == right and external_enum(left, bindings) else None
            if operation in ('+', '-', '*', '/', '%'):
                left = expression(node.child_by_field_name('left'))
                right = expression(node.child_by_field_name('right'))
                if (operation == '+' and left in SCALAR_TYPES | {'object'} and
                        right in SCALAR_TYPES | {'object'} and 'string' in (left, right)):
                    return scalar_string_result(left, right)
                # An array Length is not a compile-time constant, so
                # subtraction from a declared Int32 parameter cannot acquire
                # an integral constant-expression conversion to another slot.
                lhs, rhs = node.child_by_field_name('left'), node.child_by_field_name('right')
                if (operation == '-' and left == right == 'int' and lhs and rhs and rhs.type == 'identifier' and
                        declared_parameter_array_length(lhs) == 'int'):
                    spelling = text(rhs, raw, codec).removeprefix('@')
                    if (parameter_types.get(spelling) == 'int' and identifier_type(spelling, rhs) == 'int' and
                            spelling not in switch_names and not any(
                                spelling in bindings.local_declarations(b, raw, codec) for b in blocks)):
                        return 'int'
                # String.Length is a runtime Int32 value, not an integral
                # constant expression. Only exact declared string parameters
                # and a plain Int32 literal enter this subtraction proof.
                if (operation == '-' and left == right == 'int' and lhs and rhs and
                        lhs.type == 'member_access_expression' and rhs.type == 'integer_literal'):
                    instance, leaf = lhs.child_by_field_name('expression'), lhs.child_by_field_name('name')
                    if (instance and instance.type == 'identifier' and leaf and text(leaf, raw, codec) == 'Length'):
                        name = text(instance, raw, codec).removeprefix('@')
                        info = bindings.external_types.get('System.String', ())
                        if (parameter_types.get(name) == 'string' and identifier_type(name, instance) == 'string' and
                                name not in switch_names and not any(name in bindings.local_declarations(b, raw, codec) for b in blocks) and
                                len(info) > 4 and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                                'System.String' not in bindings.types and 'Length' in info[2] and info[4].get('Length') == 'int'):
                            return 'int'
                # Exact built-in floating arithmetic has a floating result;
                # unlike integral constant expressions it cannot silently
                # select a narrower integral/enum overload. Keep the existing
                # abstention for all other numeric expression forms.
                numeric = {'int', 'long', 'char', 'float', 'double'}
                if left in numeric and right in numeric and (left in ('float', 'double') or right in ('float', 'double')):
                    return 'double' if 'double' in (left, right) else 'float'
            return None
        if node.type == 'member_access_expression' and owner:
            if not contextual_pair:
                value = bindings.linq_source_member_value(node, method, owner, raw, codec, aliases or {})
                if value in SCALAR_TYPES | {'object'}:
                    return value
                # The same lexical and access proof can expose an exact
                # closed source-class member (including a nested caller's
                # readable member on its declaring outer class).
                if (value and value.startswith('@global::') and not any(c in value for c in ('!', '~', '<', '?')) and
                        bindings.resolve(('', value[1:])) in bindings.classes):
                    return value
            receiver, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
            if not receiver or not name or name.type != 'identifier':
                return None
            spelling = text(name, raw, codec).removeprefix('@')
            # A proved primitive String value may be a declared source
            # field/getter rather than a nominal CLI receiver reference.
            # Preserve only an exact public CLR scalar getter signature.
            info = bindings.external_types.get('System.String', ())
            member_value = info[4].get(spelling) if len(info) > 4 and isinstance(info[4], dict) else None
            if (member_value in SCALAR_TYPES | {'object'} and info[0] == 'class' and
                    info[1][:1] == ('System.Object',) and 'System.String' not in bindings.types and
                    spelling in info[2] and expression(receiver) == 'string'):
                return member_value
            if invocation.type == 'invocation_expression' and declared_parameter_array_length(node) == 'int':
                return 'int'
            if invocation.type == 'constructor_initializer' and not contextual_pair:
                # These CLR members are exact only on their intrinsic type,
                # not similarly named source fields or collection encodings.
                if receiver.type == 'predefined_type' and text(receiver, raw, codec) == 'string' and spelling == 'Empty':
                    info = bindings.external_types.get('System.String', ())
                    if (info and info[0] == 'class' and 'System.String' not in bindings.types and
                            'Empty' in info[2] and len(info) > 21 and
                            info[21].get('Empty') == '@external::System.String'):
                        return 'string'
                if receiver.type == 'identifier' and spelling == 'Length':
                    parameter_name = text(receiver, raw, codec).removeprefix('@')
                    value = parameter_types.get(parameter_name)
                    declarations = [p.child_by_field_name('type') for p in parameters.named_children
                                    if p.type == 'parameter' and (n := p.child_by_field_name('name')) and
                                    text(n, raw, codec).removeprefix('@') == parameter_name] if parameters else []
                    declared = declarations[0] if len(declarations) == 1 else None
                    rank = declared.child_by_field_name('rank') if declared and declared.type == 'array_type' else None
                    info = bindings.external_types.get('System.Array', ())
                    if (rank and text(rank, raw, codec) == '[]' and value and value.endswith('[]') and '[' not in value[:-2] and
                            info and info[0] == 'class' and 'System.Array' not in bindings.types and
                            'Length' in info[2] and len(info) > 4 and info[4].get('Length') == 'int'):
                        return 'int'
            if (not contextual_pair and receiver.type == 'identifier' and
                    text(receiver, raw, codec).removeprefix('@') in switch_names):
                kind = bindings.switch_case_pattern_kind(receiver, method, raw, codec)
                value = value_type(kind, raw, codec, bindings, owner, method, aliases)
                if value and value.startswith('@external::') and value[11:] not in bindings.types:
                    info = bindings.external_types.get(value[11:], (None,))
                    if info[0] in ('class', 'struct', 'interface'):
                        result = bindings.external_member((owner, value[1:]), spelling)
                        if (result and result.startswith('@external::') and result[11:] not in bindings.types and
                                bindings.external_types.get(result[11:], (None,))[0] in ('class', 'struct', 'interface')):
                            return result
            if contextual_pair and receiver.type == 'identifier' and text(receiver, raw, codec).removeprefix('@') == contextual_pair[1]:
                result = bindings.contextual_pair_member(node, contextual_pair[1], contextual_pair[2], raw, codec)
                return result[1][1:] if result and result[1].startswith('#') else None
            if receiver.type in ('this', 'base'):
                if static_scope(method, raw, codec):
                    return None
                target = owner if receiver.type == 'this' else bindings.resolve(bindings.bases.get(owner), base=True)
            else:
                shadows = local_names(method, raw, codec)
                if shadows is None:
                    return None
                root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
                if not root and receiver.type == 'identifier':
                    root = bindings.implicit_member(receiver, method, owner, raw, codec, shadows)
                elif not root and receiver.type == 'member_access_expression':
                    root = bindings.chain_receiver(receiver, method, owner, raw, codec, aliases or {}, shadows)
                target = bindings.resolve_receiver(root)
            reference = (bindings.bases.get(owner) if receiver.type == 'base' else
                         bindings.receiver_reference(root, owner) if receiver.type != 'this' and root else None)
            if not target and reference:
                if receiver.type in ('identifier', 'member_access_expression') and root and root[0] == 'type':
                    kind = scalar_tuple_item(reference, spelling)
                    if kind:
                        return kind
                external = bindings.external_member(reference, spelling)
                if external in SCALAR_TYPES | {'object'}:
                    return external
            if not target and receiver.type == 'identifier':
                qualifier = text(receiver, raw, codec).removeprefix('@')
                shadows = local_names(method, raw, codec)
                if shadows is None or qualifier in shadows or bindings.declared_value_member(owner, qualifier):
                    return exact_external_scalar(node)
                reference = bindings.reference(receiver, owner, method, raw, codec, aliases or {})
                target = bindings.resolve(reference)
                if reference and reference[1].startswith('external::'):
                    info = bindings.external_types.get(reference[1][10:])
                    kind = '@' + reference[1]
                    if external_enum(kind, bindings) and spelling != 'value__' and spelling in info[2]:
                        return kind
                if target in bindings.enum_members:
                    source_enum = bindings.source_enum_key_reference(node, method, owner, raw, codec, aliases or {})
                    return '@' + source_enum if source_enum else None
                if target:
                    return bindings.scalar_member(target, spelling, owner, True, reference)
                return (bindings.static_external_argument_value(node, method, owner, raw, codec, aliases or {}) or
                        exact_external_scalar(node))
            if target:
                value = bindings.scalar_member(target, spelling, owner, False, reference,
                                               base_access=receiver.type == 'base')
                if value is not None:
                    return value
                # A source instance may inherit an exact public CLI nominal
                # getter. Require a proven closed lexical receiver and the
                # complete unhidden source/CLR base path; do not infer from a
                # member name or a runtime object's actual class.
                if (receiver.type == 'identifier' and root and root[0] == 'type' and reference and
                        target in bindings.classes and chr(96) not in target and
                        not any(c in reference[1] for c in ('<', '!', '~', '?', '['))):
                    inherited = bindings.source_class_external_getter(target, spelling, owner)
                    if inherited and inherited[1].startswith('external::'):
                        external_name = inherited[1][10:]
                        if (external_name not in bindings.types and
                                bindings.external_types.get(external_name, (None,))[0] == 'class'):
                            return '@' + inherited[1]
                return None
            static_value = bindings.static_source_member_value(node, method, owner, raw, codec, aliases or {})
            if static_value:
                return static_value
            # A fully verified external getter chain can also start at a
            # nominal dictionary value or a source indexer result.
            return exact_external_scalar(node)
        if node.type == 'identifier':
            declared_kind = bindings.positive_pattern_kind(node, method, raw, codec) or bindings.explicit_out_kind(node, method, raw, codec)
            if declared_kind:
                return value_type(declared_kind, raw, codec, bindings, owner, method, aliases)
            return identifier_type(spelling.removeprefix('@'), node)
        if node.type == 'prefix_unary_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            if (node.children[0].type not in ('+', '-') or len(children) != 1 or
                    children[0].type not in ('integer_literal', 'real_literal')):
                return None
            return expression(children[0])
        if node.type in ('integer_literal', 'real_literal'):
            return numeric_literal_type(node.type, spelling)
        kind = {'string_literal': 'string', 'verbatim_string_literal': 'string', 'raw_string_literal': 'string',
                'boolean_literal': 'bool', 'character_literal': 'char'}.get(node.type)
        return None if kind == 'string' and spelling.lower().endswith('u8') else kind

    arguments = (invocation.child_by_field_name('subscript') if invocation.type == 'element_access_expression'
                 else next((c for c in invocation.named_children if c.type == 'argument_list'), None)
                 if invocation.type == 'constructor_initializer' else invocation.child_by_field_name('arguments'))
    if not arguments:
        return None
    tuple_out = any(c.type == 'argument' and any(x.type == 'tuple_expression' for x in c.named_children)
                    for c in arguments.named_children) and exact_tuple_out_call(
                        arguments, invocation.child_by_field_name('function'))
    result, names, modes = [], [], []
    proved_switch_array = False
    for argument in arguments.named_children:
        if argument.type == 'comment':
            continue
        if argument.type != 'argument':
            return None
        mode = next((c.type for c in argument.children if c.type in ('ref', 'out', 'in')), '')
        modes.append(mode)
        name = argument.child_by_field_name('name')
        children = [c for c in argument.children if (c.is_named or c.type == 'this') and
                    c != name and c.type != 'comment']
        if len(children) != 1:
            return None
        operand = children[0]
        if operand.type == 'declaration_expression':
            # A typed out declaration is the exact argument type, not a read.
            kind = out_declaration_value(operand) if mode == 'out' else None
        elif tuple_out and not mode and operand.type == 'tuple_expression':
            from csharp_receiver_binding import scalar_tuple_reference
            reference = scalar_tuple_reference(operand, owner, raw, codec, expression)
            kind = '@' + reference[1] if reference else None
        else:
            kind = expression(operand)
            if kind is None and not mode and switch_sections:
                kind = switch_params_array(operand, argument)
                proved_switch_array = kind is not None
        if kind is None:
            return None
        result.append(kind)
        names.append(text(name, raw, codec).removeprefix('@') if name else None)
    function = invocation.child_by_field_name('function')
    if function and function.type == 'member_access_expression':
        function = function.child_by_field_name('name')
    type_arguments = []
    if function and function.type == 'generic_name':
        items = next((c for c in function.named_children if c.type == 'type_argument_list'), None)
        if not items:
            return None
        for item in items.named_children:
            if item.type == 'comment':
                continue
            value = value_type(item, raw, codec, bindings, owner, method, aliases)
            if not value:
                return None
            type_arguments.append(value)
    if proved_switch_array:
        values = ScalarArguments(result, names, type_arguments, modes)
        values.switch_params_array = True
        return values
    return ScalarArguments(result, names, type_arguments, modes) if any(names) or type_arguments or any(modes) else result


def type_indexer_operand(node, method, owner, raw, codec, bindings, aliases):
    """Exact System.Type operand, including a verified inherited GetType()."""
    type_value = '@external::System.Type'
    if ('System.Type' in bindings.types or
            bindings.external_types.get('System.Type', (None,))[0] != 'class' or node.has_error):
        return None
    if node.type == 'typeof_expression':
        return type_value if node.child_by_field_name('type') else None
    if node.type == 'identifier':
        receiver = bindings.receiver(node, method, owner, raw, codec, aliases)
        reference = bindings.receiver_reference(receiver, owner) if receiver and receiver[0] == 'type' else None
        return type_value if reference and reference[1] == 'external::System.Type' else None
    if node.type == 'member_access_expression':
        reference = bindings.external_expression_reference(node, method, owner, raw, codec, aliases)
        return type_value if reference and reference[1] == 'external::System.Type' else None
    if node.type == 'conditional_expression':
        left, right = (node.child_by_field_name(side) for side in ('consequence', 'alternative'))
        if left and right and all(type_indexer_operand(value, method, owner, raw, codec, bindings, aliases) == type_value
                                  for value in (left, right)):
            return type_value
        return None
    if node.type == 'element_access_expression':
        from csharp_extension_binding import external_array_invocation
        vector, subscript = node.child_by_field_name('expression'), node.child_by_field_name('subscript')
        rows = [part for part in subscript.named_children if part.type != 'comment'] if subscript else []
        if (not vector or vector.type != 'invocation_expression' or len(rows) != 1 or
                rows[0].type != 'argument' or rows[0].child_by_field_name('name')):
            return None
        values = [part for part in rows[0].children if part.type != 'comment']
        if (len(values) != 1 or values[0].type != 'integer_literal' or
                numeric_literal_type(values[0].type, text(values[0], raw, codec)) != 'int'):
            return None
        return type_value if external_array_invocation(
            vector, method, owner, raw, codec, bindings, aliases) == type_value else None
    if node.type != 'invocation_expression':
        return None
    function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
    if not function or function.type != 'member_access_expression' or not args or args.named_children:
        return None
    receiver, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
            text(member, raw, codec).removeprefix('@') != 'GetType'):
        return None
    # Object.GetType is a known nominal method return in CLI metadata.
    # A source receiver must have a complete class path without a hiding
    # member. Unknown bases or unchecked external classes do not prove it.
    if bindings.external_nominal_method_result((owner, 'external::System.Object'), 'GetType', []) != (
            owner, 'external::System.Type'):
        return None
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases)
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not reference:
        nominal = bindings.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
        if nominal and nominal.startswith('@external::'):
            reference = owner, nominal[1:]
    if not reference:
        return None
    if reference[1] == '#object' or reference[1] == 'external::System.Object':
        return type_value
    if reference[1].startswith('external::'):
        name = reference[1][10:]
        if (name not in bindings.types and bindings.external_types.get(name, (None,))[0] == 'interface' and
                bindings.external_extension_safe(reference, 'GetType')):
            # An ordinary interface instance can use Object.GetType; the
            # complete interface member inventory excludes a hiding member.
            return type_value
    current, seen = bindings.resolve(reference), set()
    while current in bindings.classes:
        if (current in seen or current in bindings.incomplete_type_bases or
                (current, 'GetType') in bindings.scalar_members or
                (current, 'GetType') in bindings.method_returns or
                (current, 'GetType') in bindings.nested_names):
            return None
        seen.add(current)
        if current not in bindings.base_types:
            return type_value
        base = bindings.bases.get(current)
        if base and base[1] == 'external::System.Object':
            return type_value
        current = bindings.resolve(base, base=True)
    return None


def indexer_scalar_arguments(node, method, owner, raw, codec, bindings, aliases):
    """Exact ordered indexer operands, including primitive arithmetic in loops."""
    from csharp_extension_binding import primitive_receiver
    values = scalar_arguments(node, method, raw, codec, bindings, owner, aliases)
    if values is not None or node.type != 'element_access_expression' or node.has_error:
        return values
    args = node.child_by_field_name('subscript')
    if not args:
        return None
    values = []
    for argument in args.named_children:
        if argument.type == 'comment':
            continue
        children = [c for c in argument.children if c.type != 'comment']
        if (argument.type != 'argument' or argument.child_by_field_name('name') or
                len(children) != 1 or not children[0].is_named):
            return None
        value = primitive_receiver(children[0], method, owner, raw, codec, bindings, aliases)
        if value not in SCALAR_TYPES | {'object'}:
            value = type_indexer_operand(children[0], method, owner, raw, codec, bindings, aliases)
            if value is None:
                return None
        values.append(value)
    return values or None


def exact_zero_source_scalar_extension_result(call, method, owner, raw, codec, bindings, aliases,
                                              extensions, namespaces, allow_member=False):
    """Exact fixed source scalar extension signature, guarded CLR and source scope."""
    from csharp_extension_binding import (EXTERNAL_PRIMITIVES, PRIMITIVES, cli_extension_absent,
                                          primitive_receiver)
    from csharp_assembly_types import valid_extension_namespace
    if (call.type != 'invocation_expression' or call.has_error or not namespaces or '' not in namespaces or
            extensions.static_import or not extensions.global_scope_complete or
            not bindings.source_extension_inventory_complete or
            any(not valid_extension_namespace(scope) for scope in namespaces) or
            any(imported.split('.')[0] in bindings.global_aliases for imported in extensions.imports)):
        return None
    function, args = call.child_by_field_name('function'), call.child_by_field_name('arguments')
    receiver, member = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if function and function.type == 'member_access_expression' else (None, None)
    if (not receiver or receiver.type not in (('identifier','member_access_expression') if allow_member else ('identifier',)) or not member or member.type != 'identifier' or
            not args or any(c.type != 'comment' for c in args.named_children)):
        return None
    name = text(member, raw, codec).removeprefix('@')
    if name not in extensions.methods or not cli_extension_absent(name, bindings, namespaces):
        return None
    actual = primitive_receiver(receiver, method, owner, raw, codec, bindings, aliases or {})
    nominal = next((kind for kind, primitive in EXTERNAL_PRIMITIVES.items() if primitive == actual), None)
    if (actual not in PRIMITIVES or not nominal or nominal[11:] in bindings.types or
            not bindings.external_extension_safe((owner, nominal[1:]), name)):
        return None
    location = extensions.resolve(name, actual, 0, namespaces, [], bindings=bindings, require_applicable=True)
    candidates = [row for row in extensions.methods[name] if row[1] == location and row[0] in namespaces]
    if len(candidates) != 1:
        return None
    signature = candidates[0][10]
    result = extensions.scalar_returns.get(location)
    if result is None:
        # A declared CLR intrinsic return alias such as Int64 is the same
        # static type as the keyword long. Retain this only for an exact
        # selected extension whose nominal return and intrinsic value-type
        # identity are independently present in the complete CLR catalog.
        declared = extensions.nominal_returns.get(location)
        primitive = EXTERNAL_PRIMITIVES.get(declared)
        if primitive in SCALAR_TYPES - {'string'} and declared.startswith('@external::'):
            nominal, base = declared[11:], bindings.external_types.get('System.ValueType')
            info = bindings.external_types.get(nominal)
            if (nominal not in bindings.types and 'System.ValueType' not in bindings.types and
                    info and info[0] == 'struct' and info[1][:1] == ('System.ValueType',) and
                    base and base[0] == 'class' and base[1][:1] == ('System.Object',)):
                result = primitive
    if (signature is None or signature.generic_arity or signature.params or signature.constraints or
            any(signature.optional) or any(signature.modes) or list(signature) != [actual] or result not in PRIMITIVES):
        return None
    return result


def exact_boxed_struct_optional_string_extension_result(call, method, owner, raw, codec, bindings, aliases,
                                                         extensions, namespaces):
    """Exact zero-supplied string result with standard struct boxing and one optional string."""
    from csharp_extension_binding import cli_extension_absent
    from csharp_assembly_types import valid_extension_namespace
    if (call.type != 'invocation_expression' or call.has_error or not namespaces or '' not in namespaces or
            extensions.static_import or not extensions.global_scope_complete or
            not bindings.source_extension_inventory_complete or
            any(not valid_extension_namespace(scope) for scope in namespaces) or
            any(imported.split('.')[0] in bindings.global_aliases for imported in extensions.imports)):
        return None
    function, args = call.child_by_field_name('function'), call.child_by_field_name('arguments')
    receiver, member = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if function and function.type == 'member_access_expression' else (None,None)
    if (not receiver or receiver.type != 'member_access_expression' or not member or member.type != 'identifier' or
            not args or any(c.type != 'comment' for c in args.named_children)):
        return None
    name = text(member, raw, codec).removeprefix('@')
    if name not in extensions.methods or not cli_extension_absent(name, bindings, namespaces):
        return None
    actual = bindings.linq_source_member_value(receiver, method, owner, raw, codec, aliases or {})
    if not actual or not actual.startswith('@external::') or actual[11:] in bindings.types:
        return None
    info = bindings.external_types.get(actual[11:])
    if (not info or info[0] != 'struct' or info[1][:1] != ('System.ValueType',) or
            not bindings.external_extension_safe((owner, actual[1:]), name)):
        return None
    location = extensions.resolve_external_struct(name, actual, 0, namespaces, [], bindings)
    candidates = [row for row in extensions.methods[name] if row[1] == location and row[0] in namespaces]
    if len(candidates) != 1:
        return None
    sig = candidates[0][10]
    if (sig is None or sig.generic_arity or sig.params or sig.constraints or any(sig.modes) or
            list(sig) != ['object', 'string'] or list(sig.optional) != [False, True] or
            extensions.scalar_returns.get(location) != 'string'):
        return None
    return 'string'


def extension_indexer_concat_arguments(node, method, owner, raw, codec, bindings, aliases, extensions, namespaces):
    """Exact two-key (int,string) vector with a boxed source extension string concatenation."""
    if node.type != 'element_access_expression' or node.has_error:
        return None
    subscript = node.child_by_field_name('subscript')
    rows = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
    parts = [[c for c in row.children if c.type != 'comment'] if row.type == 'argument' else [] for row in rows]
    if len(parts) != 2 or any(len(p) != 1 for p in parts):
        return None
    first, second = parts[0][0], parts[1][0]
    if first.type != 'identifier' or second.type != 'binary_expression':
        return None
    root = bindings.receiver(first, method, owner, raw, codec, aliases or {})
    ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not ref or ref[1] != '#int':
        return None
    roles = []
    pending = [second]
    while pending:
        part = pending.pop()
        if part.type == 'binary_expression':
            operator = part.child_by_field_name('operator')
            left, right = part.child_by_field_name('left'), part.child_by_field_name('right')
            if not operator or operator.type != '+' or not left or not right:
                return None
            pending.extend((right, left))
        elif part.type == 'invocation_expression':
            if exact_boxed_struct_optional_string_extension_result(part, method, owner, raw, codec,
                    bindings, aliases, extensions, namespaces) != 'string':
                return None
            roles.append('extension')
        elif part.type == 'member_access_expression':
            if bindings.linq_source_member_value(part, method, owner, raw, codec, aliases or {}) != 'string':
                return None
            roles.append('getter')
        elif part.type in ('string_literal','verbatim_string_literal','raw_string_literal') and not text(part, raw, codec).lower().endswith('u8'):
            roles.append('literal')
        else:
            return None
        if len(roles) + len(pending) > 3:
            return None
    return ['int', 'string'] if sorted(roles) == ['extension', 'getter', 'literal'] else None


def indexer_extension_scalar_arguments(node, method, owner, raw, codec, bindings, aliases, extensions, namespaces):
    """One exact source extension result as a direct scalar indexer key."""
    if node.type != 'element_access_expression' or node.has_error:
        return None
    subscript = node.child_by_field_name('subscript')
    rows = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
    if len(rows) == 2:
        return extension_indexer_concat_arguments(node, method, owner, raw, codec, bindings, aliases, extensions, namespaces)
    if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
        return None
    parts = [c for c in rows[0].children if c.type != 'comment']
    if len(parts) != 1 or parts[0].type != 'invocation_expression':
        return None
    call = parts[0]
    result = exact_zero_source_scalar_extension_result(call, method, owner, raw, codec, bindings, aliases,
                                                       extensions, namespaces)
    return [result] if result else None


def closed_source_indexer_arguments(node, method, owner, raw, codec, bindings, aliases):
    """A closed source indexer may use an exact primitive tuple key."""
    from csharp_extension_binding import dictionary_key_reference
    values = indexer_scalar_arguments(node, method, owner, raw, codec, bindings, aliases)
    if values is not None or node.type != 'element_access_expression' or node.has_error:
        return values
    args = node.child_by_field_name('subscript')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
        return None
    children = [c for c in rows[0].children if c.type != 'comment']
    if len(children) != 1 or children[0].type != 'tuple_expression':
        return None
    key = dictionary_key_reference(children[0], method, owner, raw, codec, bindings, aliases, None)
    return ['@' + key] if key and key.startswith('tuple::<') else None


def infer_external_arguments(formal, actual, inferred, bindings=None):
    """Match an invariant external class by its exact constructed type."""
    from csharp_receiver_binding import generic_parts
    if actual in SCALAR_TYPES | {'object', 'null'}:
        return False
    if not actual.startswith('@external::'):
        # Inference into an external generic CLASS requires a matching
        # constructed base. A complete source-only class ancestry excludes
        # that base, even if a user conversion exists. An interface target,
        # unknown base or external-derived class is still unproved.
        left = generic_parts(formal)
        if (bindings and left and left[0].startswith('@external::') and
                bindings.external_types.get(left[0][11:], (None,))[0] == 'class' and
                actual.startswith('@global::') and not any(c in actual for c in ('!', '~', '?'))):
            target = bindings.resolve(('', actual[1:]))
            if target in bindings.classes:
                hierarchy = bindings.source_hierarchy(target)
                if hierarchy and not hierarchy & bindings.incomplete_type_bases:
                    return False
        return None
    left, right = generic_parts(formal), generic_parts(actual)
    if not left or not right or left[0] != right[0] or len(left[1]) != len(right[1]):
        return None
    for pattern, value in zip(left[1], right[1]):
        if pattern.startswith('#~'):
            index = int(pattern[2:])
            kind = value[1:] if value.startswith('#') else '@' + value
            if index in inferred and inferred[index] != kind:
                return None
            inferred[index] = kind
        elif pattern != value:
            return None
    return True


def substitute_external_parameter(kind, inferred):
    def replace(match):
        value = inferred[int(match.group(1))]
        return value[1:] if value.startswith('@') else '#' + value
    return re.sub(r'#~(\d+)', replace, kind)


def constraints_satisfied(signature, inferred, bindings):
    if not signature.constraints:
        return True
    if not bindings:
        return False
    for index, base, constructor in signature.constraints:
        actual = inferred.get(index)
        if not actual:
            return False
        if base == 'class' and not bindings.reference_type(actual):
            return False
        if base == 'struct':
            # Non-nullable value types only; unknown/open/nullable types
            # and unconstrained type parameters are not proof of struct.
            if actual not in SCALAR_TYPES - {'string'}:
                if '!' in actual or '~' in actual:
                    return False
                if actual.startswith('@global::') and not actual.endswith(('[]', '?')):
                    kind = bindings.kinds.get(bindings.resolve(('', actual[1:])))
                    if kind not in ('struct', 'enum'):
                        return False
                elif actual.startswith('@external::') and not actual.endswith(('[]', '?')):
                    if chr(96) in actual or bindings.external_types.get(actual[11:], (None,))[0] != 'struct':
                        return False
                else:
                    return False
        if base and base not in ('class', 'struct') and not (bindings.implicit_conversion(actual, base) or
                         base == '@external::System.Enum' and known_enum(actual, bindings)):
            if not actual.startswith('@global::'):
                return False
            current = bindings.resolve(('', actual[1:]))
            seen, matched = set(), False
            while current and current not in seen:
                seen.add(current)
                reference = bindings.bases.get(current)
                if not reference:
                    break
                if '@' + reference[1] == base:
                    matched = True
                    break
                current = bindings.resolve(reference, base=True)
                if current and '@global::' + current.replace('+', '.') == base:
                    matched = True
                    break
            if not matched:
                return False
        if constructor:
            if not actual.startswith('@global::'):
                return False
            owner = bindings.resolve(('', actual[1:]))
            if owner not in bindings.public_default_constructors or owner in bindings.abstract_types:
                return False
    return True


def incompatible_leading_argument(arguments, formal, bindings):
    """Exclude a string/class mismatch even if later parameters are unknown."""
    if not arguments or not formal or any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())):
        return False
    actual = arguments[0]
    if actual == 'string':
        other = formal
    elif formal == 'string':
        other = actual
    else:
        return False
    if not other.startswith('@global::') or not bindings.conversion_safe((other,)):
        return False
    owner = bindings.resolve(('', other[1:]))
    return owner in bindings.classes and bindings.source_hierarchy(owner) is not None


def exact_named_bool_identity_winner(arguments, targets, signatures):
    """An exact named Boolean identity beats every nonidentity conversion."""
    if (not isinstance(arguments, ScalarArguments) or not arguments or any(value != 'bool' for value in arguments) or
            not all(arguments.names) or len(set(arguments.names)) != len(arguments.names) or
            any(arguments.modes) or arguments.type_arguments):
        return None
    exact = []
    for target in targets:
        sig = signatures.get(target)
        if not isinstance(sig, ScalarSignature):
            return None
        if any(name not in sig.names for name in arguments.names):
            continue
        positions = [sig.names.index(name) for name in arguments.names]
        if any(not optional and position not in positions for position, optional in enumerate(sig.optional)):
            continue
        modes = [sig.modes[p] for p in positions]
        if any(mode in ('ref', 'out') for mode in modes):
            continue
        if (sig.generic_arity or sig.constraints or sig.params or any(modes) or
                any(value.startswith('?') or '!' in value or '~' in value for value in sig)):
            return None
        if all(sig[position] == 'bool' for position in positions):
            exact.append(target)
    # Do not decide optional-parameter ties here. An exactly matching
    # supplied vector uniquely dominates every candidate needing a conversion.
    return exact[0] if len(exact) == 1 else None


def exact_external_identity_winner(arguments, targets, signatures, bindings=None):
    """Identity is better than every nonidentity conversion for each argument.

    This narrow proof does not need to decide whether an unrelated external
    class has a user-defined conversion. Require ordinary positional closed
    signatures, at least one exact external nominal argument, and no
    target-typed expressions/generic/params/ref complications.
    """
    if (not arguments or any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or
            getattr(arguments, 'type_arguments', ())):
        return None
    def external(value):
        return value.startswith('@external::') and not any(c in value for c in ('<', '`', '!', '?'))
    nominal_argument = any(external(a) for a in arguments)
    # A known scalar identity also beats a conversion to an external
    # structure. Restrict to one non-string scalar and a verified closed
    # struct formal; never infer whether that conversion exists.
    scalar_struct_competitor = (bindings and len(arguments) == 1 and
        arguments[0] in SCALAR_TYPES - {'string'} and any(
            external(value) and bindings.external_types.get(value[11:], (None,))[0] == 'struct'
            for signature in signatures.values() if signature for value in signature))
    if not (nominal_argument or scalar_struct_competitor) or any(
            not external(a) and a not in SCALAR_TYPES | {'object'} for a in arguments):
        return None
    exact = []
    for target in targets:
        signature = signatures.get(target)
        if signature is None or any('!' in t or '~' in t or t.startswith('?') for t in signature):
            return None
        if isinstance(signature, ScalarSignature):
            if signature.generic_arity or signature.params or any(signature.modes) or signature.constraints:
                return None
            if len(arguments) > len(signature) or not all(signature.optional[len(arguments):]):
                continue
        elif len(arguments) != len(signature):
            continue
        if list(signature[:len(arguments)]) == list(arguments):
            exact.append((target, len(signature) - len(arguments)))
    if len(exact) == 1:
        return exact[0][0]
    winners = [target for target, omitted in exact if omitted == 0]
    return winners[0] if len(winners) == 1 else None


def exact_source_ref_identity_winner(arguments, targets, signatures, bindings):
    """Exact ref source slots plus one fully identical ordinary argument vector."""
    if (not bindings or not isinstance(arguments, ScalarArguments) or 'ref' not in arguments.modes or
            any(mode not in ('', 'ref') for mode in arguments.modes) or any(arguments.names) or
            arguments.type_arguments or any(type(value) is not str for value in arguments)):
        return None

    def source_class(value):
        if not value.startswith('@global::') or any(c in value for c in ('!', '~', '?', '<', chr(96))):
            return False
        matches = bindings.qualified_types.get(value[9:], ())
        target = next(iter(matches)) if len(matches) == 1 else None
        return target in bindings.classes and not bindings.type_parameters.get(target)

    def ordinary(value):
        if value in SCALAR_TYPES | {'object'} or source_class(value):
            return True
        return bool(value.startswith('@external::') and bindings.exact_closed_nominal_slot('', value[1:]))

    if any(not (source_class(value) if mode else ordinary(value)) for value, mode in zip(arguments, arguments.modes)):
        return None
    exact = []
    for target in targets:
        sig = signatures.get(target)
        if (not isinstance(sig, ScalarSignature) or sig.generic_arity or sig.params or sig.constraints or
                any(sig.optional) or len(sig) != len(arguments) or tuple(sig.modes) != tuple(arguments.modes)):
            return None
        for actual, formal, mode in zip(arguments, sig, arguments.modes):
            if (mode and actual != formal) or (not mode and not ordinary(formal)):
                return None
        if list(sig) == list(arguments):
            exact.append(target)
    return exact[0] if len(exact) == 1 else None


def exact_closed_generic_class_identity_winner(arguments, targets, signatures, bindings):
    """Identity across invariant, closed CLI class constructions.

    Do not infer variance, generic slots, user conversions or unknown
    competitors. Every other argument has the same exact scalar type.
    """
    from csharp_receiver_binding import generic_parts
    if (not bindings or not arguments or any(getattr(arguments, 'names', ())) or
            any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ()) or
            any(type(value) is not str for value in arguments)):
        return None

    def identity(value):
        # These are closed nominal slots, not variance or assignability.
        if any(c in value for c in ('!', '~', '?', '<', '>', '[', chr(96))):
            return None
        if value.startswith('external::'):
            name = value[10:]
            if name not in bindings.types and bindings.external_types.get(name, (None,))[0] in (
                    'class', 'struct', 'interface'):
                return ('external', name)
        elif value.startswith('global::'):
            # The already-bound nominal slot can be a private nested
            # type. Resolve its canonical qualified identity, not an
            # artificial access from an unrelated empty caller.
            matches = bindings.qualified_types.get(value[8:], ())
            name = next(iter(matches)) if len(matches) == 1 else None
            if (name in bindings.types and name not in bindings.incomplete_type_bases and
                    not bindings.type_parameters.get(name) and
                    bindings.kinds.get(name) in ('class', 'struct', 'record', 'interface', 'enum')):
                return ('source', name)
        return None

    def construction(value):
        if not value.startswith('@external::'):
            return None
        parts = generic_parts(value)
        if not parts:
            return None
        definition = parts[0][11:]
        _, marker, arity = definition.rpartition(chr(96))
        info = bindings.external_types.get(definition)
        # CLI generic classes directly based on Object cannot carry
        # interface/delegate variance. Do not treat a class-like delegate
        # metadata entry or source shadow as invariant evidence.
        if (not marker or not arity.isascii() or not arity.isdecimal() or int(arity) != len(parts[1]) or
                definition in bindings.types or not info or info[0] != 'class' or
                info[1][:1] != ('System.Object',)):
            return None
        slots = tuple(identity(slot) for slot in parts[1])
        return (definition, slots) if all(slots) else None

    constructed = [construction(value) for value in arguments]
    if not any(constructed) or any(not shape and value not in SCALAR_TYPES | {'object'}
                                    for value, shape in zip(arguments, constructed)):
        return None
    exact = []
    for target in targets:
        signature = signatures.get(target)
        if (not isinstance(signature, ScalarSignature) or signature.generic_arity or signature.params or
                signature.constraints or any(signature.modes) or any(signature.optional) or
                len(signature) != len(arguments)):
            return None
        same = True
        for actual, formal, shape in zip(arguments, signature, constructed):
            if not shape:
                if actual != formal:
                    return None
                continue
            other = construction(formal)
            if not other or other[0] != shape[0]:
                return None
            same &= shape == other
        if same:
            exact.append(target)
    return exact[0] if len(exact) == 1 else None


def exact_closed_source_external_base_identity_winner(arguments, targets, signatures, bindings):
    """An exact source class argument beats a different closed nominal formal.

    Complete non-generic class ancestry is required; ordinary one-slot
    overloads only. This does not decide any nonidentity conversion.
    """
    if (not bindings or not arguments or len(arguments) != 1 or any(getattr(arguments, 'names', ())) or
            any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
        return None
    value = arguments[0]
    if not value.startswith('@global::') or any(c in value for c in ('<', '!', '~', '?', '[')):
        return None
    actual = bindings.resolve(('', value[1:]))
    if not actual or actual not in bindings.classes or chr(96) in actual:
        return None
    seen, current, external = set(), actual, None
    while current:
        if current in seen or current not in bindings.classes or chr(96) in current or current in bindings.incomplete_type_bases:
            return None
        seen.add(current)
        if current not in bindings.base_types:
            break
        base = bindings.bases.get(current)
        if base and base[1].startswith('external::') and not any(c in base[1] for c in ('<', '!', '~', '?', '[')):
            external = base[1][10:]
            break
        current = bindings.resolve(base, base=True)
        if not current:
            return None
    if external is None:
        return None
    while external:
        if external in seen or external in bindings.types or chr(96) in external:
            return None
        seen.add(external)
        info = bindings.external_types.get(external)
        if not info or info[0] != 'class':
            return None
        if external == 'System.Object':
            if info[1]:
                return None
            break
        external = info[1][0] if info[1] else None
        if not external:
            return None
    exact = []
    for target in targets:
        sig = signatures.get(target)
        if (not isinstance(sig, ScalarSignature) or len(sig) != 1 or sig.generic_arity or sig.params or
                sig.constraints or any(sig.modes) or any(sig.optional)):
            return None
        formal = sig[0]
        if formal.startswith('@global::'):
            typ = bindings.resolve(('', formal[1:]))
            if typ not in bindings.classes or not typ or chr(96) in typ:
                return None
        elif formal.startswith('@external::'):
            typ = formal[11:]
            if typ in bindings.types or chr(96) in typ or bindings.external_types.get(typ, (None,))[0] != 'class':
                return None
        else:
            return None
        if formal == value:
            exact.append(target)
    return exact[0] if len(exact) == 1 else None


def exact_source_identity_winner(arguments, targets, signatures, bindings):
    """Exact source class identity against closed nominal conversion competitors."""
    if (not bindings or not arguments or any(getattr(arguments, 'names', ())) or
            any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
        return None
    def source_class(value):
        if not value.startswith('@global::') or any(c in value for c in ('!', '~', '?', '<')):
            return False
        target = bindings.resolve(('', value[1:]))
        hierarchy = bindings.source_hierarchy(target) if target in bindings.classes else None
        return bool(hierarchy and not hierarchy & bindings.incomplete_type_bases)
    if not any(source_class(a) for a in arguments) or any(
            not source_class(a) and a not in SCALAR_TYPES | {'object'} for a in arguments):
        return None
    exact = []
    for target in targets:
        signature = signatures.get(target)
        if signature is None:
            return None
        if isinstance(signature, ScalarSignature):
            if signature.params or any(signature.modes):
                return None
            if len(arguments) > len(signature) or not all(signature.optional[len(arguments):]):
                continue
            if signature.generic_arity:
                # An unrelated external generic class formal cannot infer
                # a slot from a complete source-only class path.
                if any('#~' in formal and source_class(actual) and
                       infer_external_arguments(formal, actual, {}, bindings) is False
                       for actual, formal in zip(arguments, signature)):
                    continue
                return None
            if signature.constraints:
                return None
        elif len(signature) != len(arguments):
            continue
        if any('!' in t or '~' in t or t.startswith('?') for t in signature):
            return None
        if list(signature[:len(arguments)]) == list(arguments):
            exact.append((target, len(signature) - len(arguments)))
    if len(exact) == 1:
        return exact[0][0]
    winners = [target for target, omitted in exact if omitted == 0]
    return winners[0] if len(winners) == 1 else None


def exact_explicit_generic_identity_winner(arguments, targets, signatures, bindings):
    """A unique exact closed signature wins over nonidentity competitors.

    Only positional, fully typed calls with explicit method arguments and
    complete signatures qualify. Never choose across unresolved constraints.
    """
    if (not isinstance(arguments, ScalarArguments) or not arguments or not arguments.type_arguments or
            any(arguments.names) or any(arguments.modes) or not bindings or
            any(a == 'null' or not a or any(c in a for c in ('!', '~', '?')) for a in arguments)):
        return None
    inferred = dict(enumerate(arguments.type_arguments))
    exact = []
    for target in targets:
        signature = signatures.get(target)
        if not isinstance(signature, ScalarSignature) or signature.params or any(signature.modes):
            return None
        if signature.generic_arity != len(inferred) or len(arguments) > len(signature) or not all(
                signature.optional[len(arguments):]):
            continue
        if any('!' in t or t.startswith('?') for t in signature) or not constraints_satisfied(signature, inferred, bindings):
            return None
        try:
            types = [inferred[int(t[1:])] if t.startswith('~') else substitute_external_parameter(t, inferred)
                     for t in signature]
        except (KeyError, ValueError):
            return None
        if any('~' in t or t.startswith('?') for t in types) or not bindings.conversion_safe(types):
            return None
        if types[:len(arguments)] == list(arguments):
            exact.append(target)
    return exact[0] if len(exact) == 1 else None


def exact_tuple_identity_winner(arguments, targets, signatures, bindings):
    """Choose a unique fully exact positional tuple call, never guess tuple conversions."""
    if (not arguments or any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or
            getattr(arguments, 'type_arguments', ()) or any(a == 'null' or any(c in a for c in ('!', '~', '?')) for a in arguments)):
        return None
    exact = []
    for target in targets:
        signature = signatures.get(target)
        if (signature is None or any('!' in t or '~' in t or t.startswith('?') for t in signature) or
                bindings and not bindings.conversion_safe([*arguments, *signature])):
            return None
        if isinstance(signature, ScalarSignature):
            if signature.generic_arity or signature.params or any(signature.modes) or signature.constraints:
                return None
            if len(arguments) > len(signature) or not all(signature.optional[len(arguments):]):
                continue
        elif len(arguments) != len(signature):
            continue
        if list(signature[:len(arguments)]) == list(arguments):
            exact.append(target)
    return exact[0] if len(exact) == 1 else None


def select_implicit_open_caller(arguments, targets, signatures, declaring, bindings, receiver):
    """Exactly one inferred generic identity; account for every other signature."""
    if (not bindings or not declaring or len(arguments) != 1 or any(arguments.names) or any(arguments.modes) or
            arguments.type_arguments):
        return None
    target = arguments.caller_generic_target
    if declaring != target:
        hierarchy = bindings.source_hierarchy(target)
        if (not receiver or bindings.resolve(receiver) != target or
                any(c in receiver[1] for c in ('!', '~', '?', '<', '[', chr(96))) or
                not hierarchy or declaring not in hierarchy or
                any(t not in bindings.classes or t in bindings.incomplete_type_bases or
                    bindings.type_parameters.get(t) for t in hierarchy)):
            return None
    value = arguments[0]
    if (not (open_caller_external_class_chain(value, bindings) or exact_open_sequence_identity(value, bindings)) or
            not bindings.conversion_safe([value, *(t for sig in signatures.values() for t in sig or ())])):
        return None
    exact = []
    for candidate in targets:
        sig = signatures.get(candidate)
        if not isinstance(sig, ScalarSignature) or sig.params or any(sig.modes) or not sig:
            return None
        if not all(sig.optional[1:]):
            continue
        if sig.generic_arity:
            # A complete signature without method slots in its input formals
            # cannot infer its own method type arguments from this call.
            if not any('~' in t for t in sig):
                continue
            if (sig.generic_arity != 1 or sig[0] != value or len(sig.constraints) > 1 or
                    any(c not in (arguments.caller_generic_constraint, (0, 'class', False)) for c in sig.constraints)):
                return None
            exact.append((candidate, len(sig) - 1))
            continue
        if sig[0] == 'object':
            continue  # The exact constructed reference identity wins.
        if sig[0].startswith('@global::') and not any(c in sig[0] for c in ('!', '~', '?', '<', '[', chr(96))):
            other = bindings.resolve(('', sig[0][1:]))
            hierarchy = bindings.source_hierarchy(other)
            if (hierarchy and all(t in bindings.classes and t not in bindings.incomplete_type_bases and
                                  not bindings.type_parameters.get(t) for t in hierarchy)):
                continue  # Complete unrelated source vs external classes.
        return None
    if len(exact) == 1:
        return exact[0][0]
    full = [candidate for candidate, omitted in exact if omitted == 0]
    return full[0] if len(full) == 1 else None


def select_open_caller_single_argument(arguments, targets, signatures, declaring, bindings, receiver=None):
    """Exact source/open argument identity; exclude only unrelated proved classes."""
    if len(arguments) != 1 or any(arguments.names) or any(arguments.modes):
        return None
    if declaring != arguments.caller_generic_target:
        # The typed method-owner pass has already found a single inherited
        # source group at this arity. Preserve the original receiver proof;
        # only a complete closed source ancestry can admit its base owner.
        target = arguments.caller_generic_target
        hierarchy = bindings.source_hierarchy(target)
        if (not receiver or bindings.resolve(receiver) != target or
                any(c in receiver[1] for c in ('!', '~', '?', '<', '[', chr(96))) or
                not hierarchy or declaring not in hierarchy or
                any(t not in bindings.classes or t in bindings.incomplete_type_bases or
                    bindings.type_parameters.get(t) for t in hierarchy)):
            return None
    value = arguments[0]

    def disjoint_class(left, right):
        if left.startswith('@external::'):
            left, right = right, left
        if not left.startswith('@global::') or not right.startswith('@external::'):
            return False
        target = bindings.resolve(('', left[1:]))
        hierarchy = bindings.source_hierarchy(target)
        return bool(hierarchy and all(t in bindings.classes and t not in bindings.incomplete_type_bases and
                                      not bindings.type_parameters.get(t) for t in hierarchy) and
                    open_caller_external_class_chain(right, bindings))

    exact = []
    for target in targets:
        sig = signatures.get(target)
        if (not isinstance(sig, ScalarSignature) or sig.generic_arity != 1 or sig.params or any(sig.modes) or
                len(sig.constraints) > 1 or any(c != arguments.caller_generic_constraint for c in sig.constraints) or not sig):
            return None
        if not all(sig.optional[1:]):
            continue
        if sig[0] == value:
            exact.append((target, len(sig) - 1))
        elif sig[0] == 'object':
            # A proved nominal class identity beats the ordinary reference
            # conversion to object, including a competing optional suffix.
            source = bindings.resolve(('', value[1:])) if value.startswith('@global::') else None
            hierarchy = bindings.source_hierarchy(source) if source in bindings.classes else None
            if not (hierarchy and not hierarchy & bindings.incomplete_type_bases or
                    open_caller_external_class_chain(value, bindings)):
                return None
        elif not disjoint_class(value, sig[0]):
            return None
    if len(exact) == 1:
        return exact[0][0]
    exact_arity = [target for target, omitted in exact if omitted == 0]
    return exact_arity[0] if len(exact_arity) == 1 else None


def select_open_caller_array(arguments, targets, signatures, declaring, bindings):
    """Bind an exact normal-form array call; unproved expanded params block."""
    if declaring != arguments.caller_generic_owner or any(arguments.names) or any(arguments.modes):
        return None
    exact = []
    for target in targets:
        sig = signatures.get(target)
        if (not isinstance(sig, ScalarSignature) or sig.generic_arity != 1 or any(sig.modes) or
                len(sig.constraints) > 1 or any(c != arguments.caller_generic_constraint for c in sig.constraints) or
                any(any(c in value for c in ('!', '~', '?', '<', chr(96))) for value in sig)):
            return None
        if not sig or incompatible_leading_argument(arguments, sig[0], bindings):
            continue
        if len(arguments) < len(sig) and not all(sig.optional[len(arguments):]):
            continue
        if len(arguments) > len(sig) and not sig.params:
            continue
        if list(sig) == list(arguments):
            exact.append(target)  # A params array in normal form is an identity conversion.
        else:
            return None  # No guessing expanded/optional/nominal conversions.
    return exact[0] if len(exact) == 1 else None


def exact_open_caller_identity(arguments, targets, signatures, declaring):
    """A same-owner, open-T call is provable only by a closed exact argument vector."""
    if (declaring != arguments.caller_generic_owner or any(arguments.names) or any(arguments.modes) or
            arguments.type_arguments != ('!caller',)):
        return None
    exact = []
    for target in targets:
        sig = signatures.get(target)
        if (not isinstance(sig, ScalarSignature) or sig.generic_arity != 1 or sig.params or any(sig.modes) or
                any(c != arguments.caller_generic_constraint for c in sig.constraints) or
                any('!' in value or value.startswith('?') for value in sig)):
            return None
        if len(arguments) > len(sig) or not all(sig.optional[len(arguments):]):
            continue
        if list(sig[:len(arguments)]) == list(arguments):
            exact.append((target, len(sig) - len(arguments)))
    if len(exact) == 1:
        return exact[0][0]
    winners = [target for target, omitted in exact if omitted == 0]
    return winners[0] if len(winners) == 1 else None


def select_overload(arguments, targets, signatures, require_scalar=False, bindings=None, receiver=None, declaring=None):
    if getattr(arguments, 'labelled_loop_list', False):
        return exact_closed_generic_class_identity_winner(arguments, targets, signatures, bindings)
    if getattr(arguments, 'nullable_parameter_vector', False):
        if not bindings or not bindings.conversion_safe([*arguments, *(t for sig in signatures.values() for t in sig or ())]):
            return None
        return exact_external_identity_winner(arguments, targets, signatures, bindings)
    if hasattr(arguments, 'guarded_out_callback'):
        if not bindings or declaring != arguments.guarded_out_callback or len(targets) != 1:
            return None
        sig = signatures.get(targets[0])
        if (not isinstance(sig, ScalarSignature) or sig.generic_arity or sig.params or sig.constraints or
                any(getattr(arguments, 'names', ())) or getattr(arguments, 'type_arguments', ())):
            return None
        if not arguments:
            return targets[0] if all(sig.optional) and not any(sig.modes) else None
        if len(sig) != 2 or any(sig.optional) or list(sig.modes) != ['', 'ref'] or list(arguments.modes) != ['', 'ref']:
            return None
        element = bindings.nominal_sequence_element(arguments[0])
        sequence = '@external::System.Collections.Generic.IEnumerable' + chr(96) + '1<'
        return targets[0] if element and list(sig) == [sequence + element + '>', 'string'] and arguments[1] == 'string' else None
    if getattr(arguments, 'exact_nominal_fallback', False):
        if len(arguments) != 1 or not targets:
            return None
        viable = {}
        for target in targets:
            sig = signatures.get(target)
            if (not isinstance(sig, ScalarSignature) or sig.generic_arity or sig.params or sig.constraints or
                    not sig or any('!' in t or '~' in t or t.startswith('?') for t in sig)):
                return None
            if sig.modes[0] in ('ref', 'out'):
                continue
            if any(sig.modes):
                return None
            if not all(sig.optional[1:]):
                continue
            viable[target] = sig
        return exact_external_identity_winner(arguments, list(viable), viable, bindings)
    if hasattr(arguments, 'captured_source_alias'):
        if not bindings or declaring != arguments.captured_source_alias or not bindings.conversion_safe([*arguments, *(t for sig in signatures.values() for t in sig or ())]):
            return None
        return exact_closed_source_external_base_identity_winner(arguments, targets, signatures, bindings)
    if getattr(arguments, 'switch_ref_fields', False):
        if len(targets) != 1:
            return None
        sig = signatures.get(targets[0])
        return targets[0] if (isinstance(sig, ScalarSignature) and not sig.generic_arity and not sig.params and
                              not sig.constraints and not any(sig.optional) and list(sig) == list(arguments) and
                              tuple(sig.modes) == tuple(arguments.modes)) else None
    if hasattr(arguments, 'own_open_pair_slot_identity'):
        owner, pair = arguments.own_open_pair_slot_identity
        if (not bindings or declaring != owner or len(targets) != 2 or len(arguments) != 1 or
                any(arguments.names) or any(arguments.modes) or arguments.type_arguments):
            return None
        value = arguments[0]
        exact, other = [], []
        for target in targets:
            signature = signatures.get(target)
            if (not isinstance(signature, ScalarSignature) or signature.generic_arity or signature.params or
                    signature.constraints or any(signature.modes) or any(signature.optional)):
                return None
            if list(signature) == [value]:
                exact.append(target)
            elif list(signature) == [pair]:
                other.append(target)
            else:
                return None
        return exact[0] if len(exact) == len(other) == 1 else None
    if hasattr(arguments, 'own_class_slot_identity'):
        if (not bindings or declaring != arguments.own_class_slot_identity or len(targets) != 1 or
                len(arguments) != 1 or any(arguments.names) or any(arguments.modes) or arguments.type_arguments):
            return None
        sig = signatures.get(targets[0])
        return targets[0] if (isinstance(sig, ScalarSignature) and list(sig) == list(arguments) and
                              not sig.generic_arity and not sig.params and not any(sig.modes) and
                              not any(sig.optional)) else None
    if getattr(arguments, 'implicit_open_caller', False):
        return select_implicit_open_caller(arguments, targets, signatures, declaring, bindings, receiver)
    if hasattr(arguments, 'inferred_class_slot_owner'):
        # Method type inference maps the exact caller class slot to a
        # distinct method slot. Only one unconstrained own generic method
        # with one plain identity formal qualifies; no overload guessing.
        if (not bindings or declaring != arguments.inferred_class_slot_owner or len(targets) != 1 or
                declaring not in bindings.classes or len(arguments) != 1 or
                bindings.type_parameters.get(declaring, ()) != (arguments[0][1:],) or
                any(arguments.names) or any(arguments.modes) or arguments.type_arguments):
            return None
        signature = signatures.get(targets[0])
        return targets[0] if inferred_class_slot_signature(signature) else None
    if getattr(arguments, 'switch_params_array', False):
        # Retain the normal-form restriction after the usual complete group
        # selection; do not introduce new expanded or conversion guesses.
        ordinary = ScalarArguments(arguments, arguments.names, arguments.type_arguments, arguments.modes)
        selected = select_overload(ordinary, targets, signatures, require_scalar, bindings, receiver, declaring)
        signature = signatures.get(selected)
        return selected if (isinstance(signature, ScalarSignature) and signature.params and
                            signature.generic_arity == len(arguments.type_arguments) and
                            list(signature) == list(arguments)) else None
    if getattr(arguments, 'caller_generic_constraint', None):
        if not bindings or not bindings.conversion_safe([*arguments, *(t for sig in signatures.values()
                                                                       for t in sig or ())]):
            return None
        if getattr(arguments, 'caller_generic_forwarding', None):
            # A complete same-receiver group with one exact identity vector;
            # no inference or conversion to an unproved open generic type.
            if (declaring != arguments.caller_generic_forwarding or len(targets) != 1 or
                    arguments.type_arguments != ('!caller',) or any(arguments.names) or any(arguments.modes)):
                return None
            signature = signatures.get(targets[0])
            if (isinstance(signature, ScalarSignature) and signature.generic_arity == 1 and
                    not signature.params and not any(signature.modes) and
                    all(c == arguments.caller_generic_constraint for c in signature.constraints) and
                    list(signature) == list(arguments)):
                return targets[0]
            return None
        if getattr(arguments, 'caller_generic_array', False):
            return select_open_caller_array(arguments, targets, signatures, declaring, bindings)
        if hasattr(arguments, 'caller_generic_target'):
            return select_open_caller_single_argument(arguments, targets, signatures, declaring, bindings, receiver)
        return exact_open_caller_identity(arguments, targets, signatures, declaring)
    tuple_formal = any(any(value.startswith('@tuple::<') for value in signature or ())
                       for signature in signatures.values())
    if arguments is None and tuple_formal:
        return None
    if (tuple_formal and arguments and any(value.startswith('@tuple::<') for value in arguments) and
            not any(getattr(arguments, 'modes', ())) and not getattr(arguments, 'type_arguments', ())):
        return exact_tuple_identity_winner(arguments, targets, signatures, bindings)
    if (len(targets) == 1 and not require_scalar and not isinstance(arguments, ScalarArguments) and
            not any(t.startswith('?') for t in signatures.get(targets[0]) or ())):
        return targets[0]
    candidates = [signatures.get(target) for target in targets]
    if arguments is None or not candidates or any(signature is None for signature in candidates):
        return None
    names = arguments.names if isinstance(arguments, ScalarArguments) else [None] * len(arguments)
    modes = arguments.modes if isinstance(arguments, ScalarArguments) else [''] * len(arguments)
    type_arguments = arguments.type_arguments if isinstance(arguments, ScalarArguments) else ()
    convert = bindings.implicit_conversion if bindings else lambda a, b: a == b or b in WIDENING.get(a, ())
    if bindings and not bindings.conversion_safe([*arguments, *(t for s in candidates for t in s)]):
        return None
    identity = exact_named_bool_identity_winner(arguments, targets, signatures)
    if identity is None:
        identity = exact_explicit_generic_identity_winner(arguments, targets, signatures, bindings)
    if identity is None:
        identity = exact_external_identity_winner(arguments, targets, signatures, bindings)
    if identity is None:
        identity = exact_source_ref_identity_winner(arguments, targets, signatures, bindings)
    if identity is None:
        identity = exact_closed_generic_class_identity_winner(arguments, targets, signatures, bindings)
    if identity is None:
        identity = exact_source_identity_winner(arguments, targets, signatures, bindings)
    if identity is None:
        identity = exact_closed_source_external_base_identity_winner(arguments, targets, signatures, bindings)
    if identity is not None:
        return identity
    def external_conversions_known(types):
        # An impossible argument rules out the overload even if another
        # argument has an unknown external conversion.
        if any(a == 'object' and t.startswith('@external::') and t != '@external::System.Object' or
               bindings and (bindings.impossible_external_array_conversion(a, t) or
                             bindings.impossible_external_class_conversion(a, t) or
                             bindings.impossible_scalar_external_nominal_conversion(a, t)) or
               not convert(a, t) and not (a.startswith('@external::') or t.startswith(('@external::', '?')))
               for a, t in zip(arguments, types)):
            return True
        return all(not t.startswith('?') and (not (a.startswith('@external::') or t.startswith('@external::')) or convert(a, t))
                   for a, t in zip(arguments, types))

    applicable = []
    for i, signature in enumerate(candidates):
        if not isinstance(signature, ScalarSignature):
            if any(names) or len(signature) != len(arguments):
                continue
            if not external_conversions_known(signature):
                return None
            if all(convert(a, t) for a, t in zip(arguments, signature)):
                applicable.append((i, signature, 0, False, False))
            continue
        positions, used, named_out_of_order = [], set(), False
        expanded = False
        for position, name in enumerate(names):
            if name:
                if name not in signature.names:
                    break
                index = signature.names.index(name)
                named_out_of_order |= index != position
            else:
                if named_out_of_order:
                    break
                index = position
                if signature.params and index >= len(signature) - 1:
                    index = len(signature) - 1
                    expanded |= position >= len(signature) or not convert(arguments[position], signature[index])
            if index >= len(signature) or index in used and not (signature.params and index == len(signature) - 1):
                break
            used.add(index)
            positions.append(index)
        else:
            expanded |= signature.params and len(signature) - 1 not in used
            if any(not optional and p not in used for p, optional in enumerate(signature.optional)):
                continue
            parameter_modes = [signature.modes[p] for p in positions]
            if any(a != p for a, p in zip(modes, parameter_modes)):
                # An omitted 'in' can still be applicable.
                if any(p == 'in' and not a for a, p in zip(modes, parameter_modes)):
                    return None
                continue
            types = [signature[p] for p in positions]
            if expanded:
                if any(name for name, p in zip(names, positions) if p == len(signature) - 1):
                    continue
                types = [t[:-2] if p == len(signature) - 1 else t for t, p in zip(types, positions)]
            if any(t.startswith('!') for t in types):
                if not bindings or not receiver or not declaring:
                    return None
                types = [bindings.bound_value(receiver, declaring, t) if t.startswith('!') else t for t in types]
                if any(t is None for t in types):
                    return None
            generic_arity = signature.generic_arity
            if type_arguments and len(type_arguments) != generic_arity:
                continue
            if generic_arity:
                inferred = dict(enumerate(type_arguments))
                if not type_arguments:
                    applicable_inference = True
                    for argument, kind in zip(arguments, types):
                        if '#~' in kind:
                            match = infer_external_arguments(kind, argument, inferred, bindings)
                            if match is None:
                                return None
                            if not match:
                                applicable_inference = False
                                break
                            continue
                        if not kind.startswith('~') or argument == 'null':
                            continue
                        index = int(kind[1:])
                        if index in inferred and inferred[index] != argument:
                            break
                        inferred[index] = argument
                    else:
                        if not applicable_inference or len(inferred) != generic_arity:
                            continue
                        if not constraints_satisfied(signature, inferred, bindings):
                            return None
                        types = [inferred[int(t[1:])] if t.startswith('~') else
                                 substitute_external_parameter(t, inferred) for t in types]
                        if not external_conversions_known(types):
                            return None
                        if all((a == t if mode else convert(a, t)) for a, t, mode in zip(arguments, types, modes)):
                            applicable.append((i, types, len(signature) - len(used), True, expanded))
                        continue
                    continue
                if not constraints_satisfied(signature, inferred, bindings):
                    return None
                types = [inferred[int(t[1:])] if t.startswith('~') else
                         substitute_external_parameter(t, inferred) for t in types]
            # Exact ref/out/in slots can disqualify a competitor before
            # checking an unrelated uncertain external value conversion.
            if any(mode and a != t for a, t, mode in zip(arguments, types, modes)):
                continue
            if not external_conversions_known(types):
                return None
            if all((a == t if mode else convert(a, t)) for a, t, mode in zip(arguments, types, modes)):
                applicable.append((i, types, len(signature) - len(used), bool(generic_arity), expanded))
    if len(applicable) == 1:
        return targets[applicable[0][0]]
    winners = []
    for i, types, omitted, generic, expanded in applicable:
        better = True
        for j, other, other_omitted, other_generic, other_expanded in applicable:
            if i == j:
                continue
            if types == other:
                better &= ((not expanded and other_expanded) or
                           expanded == other_expanded and ((omitted == 0 and other_omitted > 0) or
                           omitted == other_omitted and not generic and other_generic))
            else:
                better &= all(t == u or a == t or (a != u and convert(t, u) and not convert(u, t))
                              for a, t, u in zip(arguments, types, other))
        if better:
            winners.append(i)
    return targets[winners[0]] if len(winners) == 1 else None
