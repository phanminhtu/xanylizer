"""Inspect C# declarations using Tree-sitter. No semantic binding is performed."""
import argparse
import codecs
import json
from pathlib import Path
import re


def create_parser():
    from tree_sitter import Language, Parser
    import tree_sitter_c_sharp

    return Parser(Language(tree_sitter_c_sharp.language()))


DECLARATIONS = {
    'class_declaration': 'class', 'struct_declaration': 'struct',
    'interface_declaration': 'interface', 'record_declaration': 'record',
    'enum_declaration': 'enum', 'delegate_declaration': 'delegate',
    'method_declaration': 'method', 'constructor_declaration': 'constructor',
    'destructor_declaration': 'destructor', 'property_declaration': 'property',
    'event_declaration': 'event', 'indexer_declaration': 'indexer',
    'accessor_declaration': 'accessor',
    'operator_declaration': 'operator', 'conversion_operator_declaration': 'conversion_operator',
    'enum_member_declaration': 'enum_member', 'local_function_statement': 'local_function',
    'lambda_expression': 'lambda', 'anonymous_method_expression': 'anonymous_method',
    'parameter': 'parameter', 'implicit_parameter': 'lambda_parameter',
    'type_parameter': 'type_parameter', 'attribute': 'attribute', 'global_statement': 'top_level_statement',
    'extern_alias_directive': 'extern_alias',
}
SCOPES = {'class', 'struct', 'interface', 'record', 'record_struct', 'enum', 'delegate',
          'method', 'constructor', 'destructor', 'property', 'event', 'indexer',
          'operator', 'conversion_operator', 'local_function', 'accessor'}
TYPE_KINDS = {'class', 'struct', 'interface', 'record', 'record_struct', 'enum', 'delegate'}


def parse_source(raw):
    """Parse original source bytes and return their codec and syntax tree."""
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        raise ValueError('UTF-32 is unsupported.')
    if raw.startswith(codecs.BOM_UTF16_LE):
        codec, encoding = 'utf-16-le', 'utf16le'
    elif raw.startswith(codecs.BOM_UTF16_BE):
        codec, encoding = 'utf-16-be', 'utf16be'
    else:
        codec, encoding = 'utf-8', 'utf8'
    source = raw.decode(codec)
    parser = create_parser()
    tree = parser.parse(raw, encoding=encoding)
    if tree.root_node.has_error:
        # Tree-sitter treats the contextual keyword as a modifier before a ternary.
        # Parse an equal-width spelling and retain the original bytes for all spans.
        shadow = re.sub(r'(?<![\w@])async(?=\s*\?(?![?.\[]))', 'asyNc', source)
        if shadow != source:
            tree = parser.parse(shadow.encode(codec), encoding=encoding)
    return codec, tree


def source_position(raw, node, codec, file):
    start = node.start_byte - node.start_point.column
    prefix = raw[start:node.start_byte].decode(codec)
    if node.start_point.row == 0:
        prefix = prefix.removeprefix('\ufeff')
    return {'file': file, 'line': node.start_point.row + 1, 'column': len(prefix.encode('utf-16-le')) // 2 + 1}



class FileSyntaxCache:
    """Bounded per-build cache of immutable projected file syntax models.

    Charge an estimated memory weight for tree bytes and declarations. Do not
    retain every tree for very large projects; reuse the retained models across
    declaration, import and binding passes, then release each file's model.
    """

    def __init__(self, budget=128 * 1024 * 1024):
        if budget < 0:
            raise ValueError('Syntax cache budget must be non-negative.')
        self.budget = budget
        self.used = 0
        self.entries = {}

    def remember(self, file, projected, parsed, syntax):
        if file in self.entries:
            raise ValueError('Duplicate syntax model: ' + file)
        weight = max(4096, len(projected) * 8 + len(syntax['declarations']) * 1024)
        if weight > self.budget - self.used:
            return
        self.entries[file] = (projected, parsed, syntax, weight)
        self.used += weight

    def attach_parsed(self, file, projected, parsed):
        entry = self.entries.get(file)
        if entry is None:
            return
        source, previous, syntax, weight = entry
        if source is not projected:
            raise ValueError('Syntax projection changed: ' + file)
        if previous is None:
            self.entries[file] = (source, parsed, syntax, weight)

    def get(self, file, projected, release=False):
        entry = self.entries.get(file)
        if entry is None:
            return None
        source, parsed, syntax, weight = entry
        # Models are valid only for the exact immutable projection passed
        # through the catalog; never reuse a same-path changed source.
        if source is not projected:
            raise ValueError('Syntax projection changed: ' + file)
        if release:
            del self.entries[file]
            self.used -= weight
        return parsed, syntax


def analyze(raw, parsed=None):
    """Return source-byte spans with exclusive ends. Accept UTF-8 and BOM-marked UTF-16."""
    codec, tree = parsed if parsed is not None else parse_source(raw)

    def text(node):
        return raw[node.start_byte:node.end_byte].decode(codec) if node else None

    def span(node):
        return {'start_byte': node.start_byte, 'end_byte': node.end_byte,
                'start_line': node.start_point.row + 1, 'end_line': node.end_point.row + 1,
                'start_byte_column': node.start_point.column, 'end_byte_column': node.end_point.column}

    def qualified(owner, name):
        return owner + '.' + name if owner else name

    declarations, diagnostics, opaque_regions = [], [], []

    def add(node, kind, name_node=None, name=None, owner='', **extra):
        name = text(name_node) if name_node else name
        declarations.append(dict(kind=kind, name=name, owner=owner or None, span=span(node),
                                 name_span=span(name_node) if name_node else None, **extra))
        return name

    stack = [(tree.root_node, '')]
    while stack:
        node, owner = stack.pop()
        if node.is_error or node.is_missing:
            diagnostics.append({'kind': 'missing' if node.is_missing else 'error',
                                'syntax': node.type, 'span': span(node)})
        if not node.is_named:
            continue
        if node.type in ('preproc_else', 'preproc_elif'):
            opaque_regions.append({'kind': node.type, 'span': span(node)})
        kind = DECLARATIONS.get(node.type)
        if node.type in ('namespace_declaration', 'file_scoped_namespace_declaration'):
            name = add(node, 'namespace', node.child_by_field_name('name'), owner=owner)
            if name:
                owner = qualified(owner, name)
        elif node.type == 'using_directive':
            alias = node.child_by_field_name('name')
            children = node.named_children
            target = children[-1] if children else None
            tokens = {child.type for child in node.children}
            add(node, 'using', target, owner=owner, alias=text(alias),
                global_using='global' in tokens, static='static' in tokens)
        elif node.type in ('field_declaration', 'event_field_declaration'):
            kind = 'field' if node.type == 'field_declaration' else 'event'
            for child in node.named_children:
                if child.type == 'variable_declaration':
                    for variable in child.named_children:
                        if variable.type == 'variable_declarator':
                            name_node = variable.child_by_field_name('name')
                            if name_node:
                                add(variable, kind, name_node, owner=owner, declaration_span=span(node))
        elif node.type == 'variable_declaration' and node.parent.type not in ('field_declaration', 'event_field_declaration'):
            for variable in node.named_children:
                if variable.type == 'variable_declarator':
                    name_node = variable.child_by_field_name('name')
                    if name_node:
                        add(variable, 'local', name_node, owner=owner, declaration_span=span(node))
        elif node.type in ('catch_declaration', 'declaration_pattern', 'declaration_expression', 'foreach_statement'):
            name_node = node.child_by_field_name('left' if node.type == 'foreach_statement' else 'name')
            if name_node and name_node.type == 'identifier':
                add(name_node, 'local', name_node, owner=owner, declaration_span=span(node))
        elif node.type == 'arrow_expression_clause' and node.parent.type in ('property_declaration', 'indexer_declaration'):
            expression = next((child for child in node.named_children if child.type != 'comment'), None)
            if expression:
                while expression.children:
                    expression = expression.children[0]
                add(node, 'expression_accessor', expression, owner=owner)
                declarations[-1]['name'] = 'get'
        elif node.type.startswith('preproc_') and node.type != 'preproc_arg':
            add(node, 'preprocessor', name=node.type.removeprefix('preproc_'), owner=owner)
        elif kind:
            if kind == 'record' and any(child.type == 'struct' for child in node.children):
                kind = 'record_struct'
            name_node = node.child_by_field_name('name')
            if kind == 'lambda_parameter':
                name_node = node
            if kind == 'operator':
                name_node = node.child_by_field_name('operator')
            if kind == 'indexer':
                name_node = next((child for child in node.children if child.type == 'this'), None)
            name = 'this' if kind == 'indexer' else None
            if kind == 'conversion_operator':
                modifier = next((child.type for child in node.children if child.type in ('implicit', 'explicit')), None)
                type_name = text(node.child_by_field_name('type'))
                if modifier and type_name:
                    name = modifier + ' operator ' + type_name
            modifiers = [text(child) for child in node.named_children if child.type == 'modifier']
            extra = {}
            specifier = next((child for child in node.named_children if child.type == 'explicit_interface_specifier'), None)
            if specifier is not None:
                extra['explicit_interface'] = text(specifier).removesuffix('.')
            if kind in TYPE_KINDS:
                parameters = next((c for c in node.named_children if c.type == 'type_parameter_list'), None)
                extra['arity'] = sum(c.type == 'type_parameter' for c in parameters.named_children) if parameters else 0
            if kind == 'method':
                parameters = node.child_by_field_name('parameters')
                first = next((c for c in parameters.named_children if c.type == 'parameter'), None) if parameters else None
                extra['this_parameter'] = bool(first and any(text(c) == 'this' for c in first.named_children
                                                              if c.type == 'modifier'))
            name = add(node, kind, name_node, name, owner, modifiers=modifiers, **extra)
            if kind == 'conversion_operator' and name:
                # Conversion declarations have no identifier name node; use
                # the actual implicit/explicit keyword as the anchor.
                anchor = next((c for c in node.children if c.type in ('implicit', 'explicit')), None)
                declarations[-1]['name_span'] = span(anchor) if anchor else None
            if kind in SCOPES and name:
                owner = qualified(owner, name)

        children = []
        current = owner
        for child in node.children:
            children.append((child, current))
            if child.type == 'file_scoped_namespace_declaration':
                name = text(child.child_by_field_name('name'))
                if name:
                    current = qualified(current, name)
        stack.extend(reversed(children))
    return {'encoding': codec, 'bom': raw.startswith((codecs.BOM_UTF8, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)),
            'parse_ok': not tree.root_node.has_error, 'semantic': False,
            'diagnostics': diagnostics, 'opaque_regions': opaque_regions, 'declarations': declarations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    parser.add_argument('--kind', action='append', default=[])
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--offset', type=int, default=0)
    args = parser.parse_args()
    if min(args.limit, args.offset) < 0:
        parser.error('Limit and offset must be non-negative.')
    try:
        result = analyze(args.file.read_bytes())
    except ImportError:
        parser.exit(1, 'Install requirements-pattern.txt to enable C# syntax analysis.\n')
    except (OSError, ValueError) as error:
        parser.exit(1, 'Syntax analysis failed: ' + str(error) + '\n')
    rows = [row for row in result['declarations'] if not args.kind or row['kind'] in args.kind]
    result['total'] = len(rows)
    result['offset'] = args.offset
    result['declarations'] = rows[args.offset:args.offset + args.limit] if args.limit else rows[args.offset:]
    result['diagnostics_total'] = len(result['diagnostics'])
    result['diagnostics'] = result['diagnostics'][:100]
    result['opaque_regions_total'] = len(result['opaque_regions'])
    result['opaque_regions'] = result['opaque_regions'][:100]
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    return int(not result['parse_ok'])


if __name__ == '__main__':
    raise SystemExit(main())
