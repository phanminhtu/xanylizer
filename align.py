"""Align consecutive C# assignments, arrows and trailing comments."""
import argparse
import codecs
import json
from pathlib import Path
import subprocess
import sys
import unicodedata

from replace_code import apply, preview, source
from replace_pattern import file_options, nodes, parser, source_files, syntax_error


def width(data, tab):
    column = 0
    for char in data.decode('utf-8'):
        if char == '\t':
            column += tab - column % tab
        elif not unicodedata.combining(char):
            column += 2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1
    return column


def anchor(node):
    kind = node.type
    if kind == 'variable_declarator':
        owner = node.parent.parent
        if owner.type not in ('field_declaration', 'local_declaration_statement', 'event_field_declaration'):
            return
        if sum(n.type == kind for n in node.parent.named_children) != 1:
            return
        return '=', owner
    if kind == 'assignment_expression':
        if node.parent.type == 'expression_statement':
            return '=', node.parent
        if node.parent.type == 'initializer_expression':
            return '=', node
    if kind in ('enum_member_declaration', 'property_declaration'):
        return '=', node
    if kind == 'arrow_expression_clause':
        return '=>', node.parent
    if kind in ('switch_expression_arm', 'lambda_expression'):
        return '=>', node


def positions(tree, lines):
    # All offsets are original UTF-8 bytes. Later passes account for earlier padding.
    groups = {'=': {}, '=>': {}, '//': {}}
    for node in nodes(tree.root_node):
        row, column = node.start_point
        if node.type == 'comment':
            if not node.text.startswith(b'//') or not lines[row][:column].strip():
                continue
            op, scope, category = '//', node.parent, 'comment'
        else:
            target = anchor(node)
            if not target:
                continue
            op, owner = target
            token = next((c for c in node.children if c.type == op), None)
            if token is None:
                continue
            row, column = token.start_point
            if owner.type == 'lambda_expression':
                while owner.parent.type not in ('block', 'declaration_list', 'argument_list',
                                                 'initializer_expression', 'compilation_unit'):
                    owner = owner.parent
                    if owner.parent is None:
                        break
            if owner.start_point.row != row or lines[row][:owner.start_point.column].strip():
                continue
            scope, category = owner.parent, owner.type
        if scope and scope.type == 'global_statement':
            scope = scope.parent
        if not scope or scope.type.startswith('preproc_') and scope.type not in ('preproc_if', 'preproc_else', 'preproc_elif'):
            continue
        line = lines[row]
        indent = line[:len(line) - len(line.lstrip(b' \t'))]
        key = (scope.id, category, indent)
        # Multiple candidates on one line cannot define a single alignment column.
        entries = groups[op]
        entries[row] = None if row in entries else (key, column)
    return groups


def align(data, tab=4):
    bom = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b''
    data = data[len(bom):]
    data.decode('utf-8')
    tree = parser.parse(data)
    if tree.root_node.has_error:
        raise ValueError(syntax_error(tree))
    lines = data.split(b'\n')
    shifts = [0] * len(lines)
    for op, entries in positions(tree, lines).items():
        pending = []
        previous = None

        def flush():
            if len(pending) < 2:
                return
            target = max(item[3] for item in pending) + 1
            for row, column, left, size in pending:
                padding = b' ' * (target - size)
                right = lines[row][column:]
                if op != '//':
                    tail = right[len(op):].lstrip(b' \t')
                    right = op.encode() + (b' ' if tail.strip() else b'') + tail
                updated = left + padding + right
                shifts[row] += len(updated) - len(lines[row])
                lines[row] = updated

        for row in sorted(entries):
            item = entries[row]
            if not item:
                continue
            key, column = item
            if previous != (row - 1, key):
                flush()
                pending.clear()
            column += shifts[row]
            left = lines[row][:column].rstrip(b' \t')
            pending.append((row, column, left, width(left, tab)))
            previous = row, key
        flush()
    result = b'\n'.join(lines)
    if result != data:
        updated = parser.parse(result)
        if updated.root_node.has_error or str(updated.root_node) != str(tree.root_node):
            raise ValueError('Alignment changed C# structure')
    return bom + result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--root', type=Path, default=Path.cwd())
    file_options(cli)
    cli.add_argument('--tab-size', type=int, default=4)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument('--preview', action='store_true')
    mode.add_argument('--apply', metavar='PREVIEW_SHA256')
    args = cli.parse_args()
    if args.tab_size < 1:
        cli.error('--tab-size must be positive')
    root = args.root.resolve()
    files = source_files(root, args)
    changes = {}
    for name in sorted(set(files)):
        file = source(root, name)
        if file.suffix.lower() != '.cs':
            cli.error('Expected C# file: ' + name)
        data = file.read_bytes()
        try:
            result = align(data, args.tab_size)
        except ValueError as error:
            raise ValueError(f'{name}: {error}') from error
        if data != result:
            changes[file] = data, result
    if args.apply is not None:
        apply(root, changes, args.apply)
    elif changes:
        preview(root, changes)
        return
    print(json.dumps({'files': len(changes)}))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f'ERROR: {error}')
