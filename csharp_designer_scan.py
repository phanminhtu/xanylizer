"""Inspect control creations outside InitializeComponent using Roslyn index evidence."""
import argparse
import hashlib
import json
from pathlib import Path

from csharp_index_evidence import semantic_index_root, verify_tracked_source
from csharp_syntax import parse_source, source_position
from csharp_type_catalog import type_catalog
from query_index import Index

CONTROL = 'System.Windows.Forms.Control'


def region_only_directives(tree):
    """Distinguish descriptive region labels from any conditional projection."""
    if tree.root_node.has_error:
        return False
    pending, seen = [tree.root_node], False
    while pending:
        node = pending.pop()
        pending.extend(node.named_children)
        if not node.type.startswith('preproc_'):
            continue
        if node.type in ('preproc_region','preproc_endregion'):
            seen = True
        elif not (node.type == 'preproc_arg' and node.parent and
                  node.parent.type in ('preproc_region','preproc_endregion')):
            return False
    return seen


def designer_scan(project, evaluated, index, root=None, file=None):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    index_root = semantic_index_root(index)
    entries = {row[0]: row for row in index.data['Types']}
    names = index.data['TypeNames']
    bases = index.data.get('TypeBases') or {}
    catalog = type_catalog(project, evaluated, root)
    owners_by_file = {}
    for type_row in catalog['types']:
        if not type_row['conflict']:
            for declaration in type_row['declarations']:
                owners_by_file.setdefault(declaration['file'], {})[declaration['start_byte']] = type_row['key']
    selected = None
    if file is not None:
        path = (root / file).resolve()
        if not path.is_relative_to(root):
            raise ValueError('File is outside the project root.')
        selected = path.relative_to(root).as_posix()
        if not any(f['file'] == selected for f in catalog['files']):
            raise ValueError('File is not in the evaluated Compile items.')
    states = {}

    def control_state(name):
        if name in states:
            return states[name]
        seen, current = set(), name
        while current and current not in seen:
            if current == CONTROL:
                result = True
                break
            if current in ('object', 'System.Object'):
                result = False
                break
            seen.add(current)
            if current in bases:
                current = bases[current]
                continue
            entry = entries.get(current)
            if not entry or entry[2] is None:
                result = None
                break
            current = names[entry[2]]
        else:
            result = None
        states[name] = result
        return result

    controls, unresolved = [], []
    issues = list(catalog['issues'])
    for entry in catalog['files']:
        relative = entry['file']
        if selected and selected != relative:
            continue
        path = (root / relative).resolve()
        if not path.is_relative_to(index_root):
            issues.append({'file': relative, 'reason': 'outside_index_root'})
            continue
        index_file = path.relative_to(index_root).as_posix()
        owners = owners_by_file.get(relative, {})
        if not owners:
            continue
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('Source changed during scan: ' + relative)
        codec, tree = parse_source(raw)
        conditional = entry['preprocessor_present'] and not region_only_directives(tree)

        def text(node):
            return raw[node.start_byte:node.end_byte].decode(codec) if node else ''

        def position(node):
            return source_position(raw, node, codec, index_file)

        def references(node):
            pos = position(node)
            return [r for r in index.at(declaring, index_file, pos['line'], pos['column'], limit=0)['items']
                    if r['relation'] == 'reference' and r['symbol']]

        verified = False
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.named_children))
            if node.type not in ('object_creation_expression', 'implicit_object_creation_expression'):
                continue
            parent, declaration, method, constructor = node.parent, None, None, None
            while parent:
                if parent.type == 'method_declaration' and method is None:
                    method = parent
                if parent.type == 'constructor_declaration' and constructor is None:
                    constructor = parent
                if parent.type == 'class_declaration':
                    declaration = parent
                    break
                parent = parent.parent
            if not declaration:
                continue
            if (method and text(method.child_by_field_name('name')).removeprefix('@') == 'InitializeComponent' and
                    not [p for p in method.child_by_field_name('parameters').named_children if p.type != 'comment']):
                continue
            declaring = owners.get(declaration.child_by_field_name('name').start_byte)
            state = control_state(declaring)
            if state is False:
                continue
            if state is None:
                unresolved.append({'file': relative, 'line': position(node)['line'], 'reason': 'owner_hierarchy_unknown'})
                continue
            if conditional:
                unresolved.append({'file': relative, 'line': position(node)['line'], 'reason': 'conditional_source'})
                continue
            if not verified:
                verify_tracked_source(index_root, index_file, raw)
                verified = True
            constructors = [r['symbol'] for r in references(node) if r['symbol']['kind'] == 'Method']
            types = {s['type'] for s in constructors}
            if len(types) != 1:
                unresolved.append({'file': relative, 'line': position(node)['line'], 'reason': 'creation_type_unknown'})
                continue
            created = types.pop()
            state = control_state(created)
            if state is False:
                continue
            if state is None:
                unresolved.append({'file': relative, 'line': position(node)['line'], 'reason': 'creation_hierarchy_unknown',
                                   'type': created})
                continue
            parent = node.parent
            target, review = '', 'Review creation and ownership'
            if parent and parent.type == 'assignment_expression' and parent.child_by_field_name('right') == node:
                left = parent.child_by_field_name('left')
                target = text(left)
                name = left.child_by_field_name('name') if left.type == 'member_access_expression' else left
                if name and any(r['symbol']['kind'] == 'Field' for r in references(name)):
                    review = 'Review with designer-move'
            elif parent and parent.type == 'variable_declarator':
                target = text(parent.child_by_field_name('name'))
                review = 'Review local lifetime and uses'
            member = (text(method.child_by_field_name('name')) if method else
                      text(constructor.child_by_field_name('name')) if constructor else 'initializer')
            controls.append({'Class': declaring, 'File': relative, 'Line': position(node)['line'], 'Type': created,
                             'Target': target, 'Member': member, 'Location': 'DesignerOutsideInitializeComponent'
                             if relative.lower().endswith('.designer.cs') else 'Code', 'Review': review})
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry['sha256']:
            raise ValueError('Source changed during scan: ' + relative)
    return {'semantic': False, 'evidence': 'Roslyn index', 'controls': controls, 'unresolved': unresolved,
            'issues': issues, 'writes_source': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--index', type=Path)
    mode.add_argument('--python-ancestry', action='store_true', help='Read-only explicit-new source/CLR ancestry inventory')
    parser.add_argument('--root', type=Path)
    parser.add_argument('--file', type=Path)
    args = parser.parse_args()
    try:
        if args.python_ancestry:
            if args.root is not None and args.root.resolve() != args.project.resolve().parent:
                raise ValueError('Python ancestry requires the evaluated project root.')
            from csharp_designer_inventory import python_designer_inventory
            result = python_designer_inventory(args.project,args.evaluated,args.file)
        else:
            result = designer_scan(args.project, args.evaluated, Index(args.index), args.root, args.file)
    except (ImportError, OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Designer scan failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(bool(result['issues'])))
