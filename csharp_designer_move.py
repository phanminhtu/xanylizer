"""Plan and validate a single control move between partial classes."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from csharp_designer_scan import CONTROL
from csharp_index_evidence import semantic_index_root, verify_tracked_source
from csharp_syntax import parse_source, source_position
from csharp_type_catalog import type_catalog
from query_index import Index

NAME = re.compile(r'[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*\Z')
LITERALS = {'integer_literal', 'real_literal', 'string_literal', 'verbatim_string_literal',
            'raw_string_literal', 'character_literal', 'boolean_literal', 'null_literal'}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class Document:
    def __init__(self, path, index_root):
        self.path = path
        self.file = path.relative_to(index_root).as_posix()
        self.raw = path.read_bytes()
        body = self.raw.removeprefix(b'\xef\xbb\xbf')
        body.decode('utf-8')
        if b'\0' in body or b'\r' in body.replace(b'\r\n', b'') or (
                b'\r\n' in body and b'\n' in body.replace(b'\r\n', b'')):
            raise ValueError('Designer moves require UTF-8 with consistent line endings.')
        verify_tracked_source(index_root, self.file, self.raw)
        self.codec, self.tree = parse_source(self.raw)
        if self.tree.root_node.has_error:
            raise ValueError('Source contains parser errors: ' + self.file)
        self.newline = b'\r\n' if b'\r\n' in body else b'\n'

    def text(self, node):
        return self.raw[node.start_byte:node.end_byte].decode(self.codec) if node else ''

    def whole_line(self, node):
        start = self.raw.rfind(b'\n', 0, node.start_byte) + 1
        end = self.raw.find(b'\n', node.end_byte)
        end = len(self.raw) if end < 0 else end + 1
        if (node.start_point.row != node.end_point.row or
                self.raw[start:end].strip() != self.raw[node.start_byte:node.end_byte] or
                any(n.type == 'comment' for n in descendants(node))):
            raise ValueError('Moved statements and fields must occupy single lines without comments.')
        return start, end

    def closing_line(self, body):
        brace = next((c for c in reversed(body.children) if c.type == '}'), None)
        if not brace:
            raise ValueError('Closing brace not found.')
        start = self.raw.rfind(b'\n', 0, brace.start_byte) + 1
        end = self.raw.find(b'\n', brace.end_byte)
        end = len(self.raw) if end < 0 else end
        line = self.raw[start:end]
        if line.strip() != b'}':
            raise ValueError('Closing braces must occupy separate lines.')
        return start, line[:len(line) - len(line.lstrip())] + b'    '


def descendants(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def children(node, kind=None):
    return [c for c in node.named_children if c.type != 'comment' and (kind is None or c.type == kind)]


def plan_move(project, evaluated, index, form):
    if not NAME.fullmatch(form):
        raise ValueError('Use a fully qualified, non-generic class name.')
    project = Path(project).resolve()
    root = project.parent
    index_root = semantic_index_root(index)
    if root != index_root:
        raise ValueError(f'Index source root {index_root} does not match project root {root}.')
    indexed_project = index.data.get('Project')
    if indexed_project and Path(indexed_project).name not in (project.name, project.stem):
        raise ValueError(f'Index project {indexed_project} does not match {project.name}.')
    if not index.data.get('CompilationFingerprint'):
        raise ValueError('Index compilation fingerprint is missing. Regenerate the index.')
    catalog = type_catalog(project, evaluated, root)
    rows = [t for t in catalog['types'] if t['key'] == form and not t['conflict']]
    entries = {t[0]: t for t in index.data['Types']}
    bases = index.data.get('TypeBases') or {}
    names = index.data['TypeNames']

    def is_control(name):
        seen = set()
        while name and name not in seen:
            if name == CONTROL:
                return True
            seen.add(name)
            if name in bases:
                name = bases[name]
            elif name in entries and entries[name][2] is not None:
                name = names[entries[name][2]]
            else:
                return False
        return False

    if len(rows) != 1 or form not in entries or not is_control(form):
        raise ValueError('Form must be an indexed WinForms control class.')
    declarations = rows[0]['declarations']
    if len(declarations) != 2 or any(d['preprocessor_present'] for d in declarations):
        raise ValueError('Move requires two unconditional partial class declarations.')
    designer_rows = [d for d in declarations if d['file'].lower().endswith('.designer.cs')]
    if len(designer_rows) != 1 or len({d['file'] for d in declarations}) != 2:
        raise ValueError('Move requires one code file and one Designer.cs file.')
    if len(entries[form]) < 9:
        raise ValueError('Regenerate the index with declaration files.')
    indexed_files = set(entries[form][8])
    expected_files = {(root / d['file']).relative_to(index_root).as_posix() for d in declarations}
    if indexed_files != expected_files:
        raise ValueError('The index contains additional or missing partial declarations.')
    designer_row = designer_rows[0]
    code_row = next(d for d in declarations if d != designer_row)
    code = Document(root / code_row['file'], index_root)
    designer = Document(root / designer_row['file'], index_root)
    hashes = {f['file']: f['sha256'] for f in catalog['files']}
    for doc, row in ((code, code_row), (designer, designer_row)):
        if digest(doc.raw) != hashes[row['file']]:
            raise ValueError('Source changed during planning.')

    def class_node(doc, row):
        found = [n for n in descendants(doc.tree.root_node) if n.type == 'class_declaration' and
                 n.child_by_field_name('name').start_byte == row['start_byte']]
        if len(found) != 1 or found[0].parent.type not in ('compilation_unit', 'namespace_declaration',
                                                           'file_scoped_namespace_declaration', 'declaration_list'):
            raise ValueError('Expected a top-level class declaration.')
        node = found[0]
        if node.parent.type == 'declaration_list' and node.parent.parent.type == 'class_declaration':
            raise ValueError('Nested forms are unsupported.')
        return node

    code_class, designer_class = class_node(code, code_row), class_node(designer, designer_row)
    code_members = children(code_class.child_by_field_name('body'))
    designer_members = children(designer_class.child_by_field_name('body'))

    def empty_args(node, doc, field):
        args = node.child_by_field_name(field)
        if args is None and field == 'arguments':
            args = next(iter(children(node, 'argument_list')), None)
        return args is not None and not children(args)

    def at(doc, node, relation, kind):
        pos = source_position(doc.raw, node, doc.codec, doc.file)
        items = index.at(form, doc.file, pos['line'], pos['column'], limit=0)['items']
        symbols = [r['symbol'] for r in items if r['relation'] == relation and r['symbol'] and
                   r['symbol']['kind'] == kind]
        if len(symbols) != 1:
            raise ValueError('Unverified ' + kind + ' at ' + doc.file + ':' + str(pos['line']))
        return symbols[0]

    def details(symbol):
        if symbol['id']:
            result = index.query('symbol', symbol['id'], detail=True, limit=0)
        else:
            result = [r for r in index.query('symbol', symbol['name'], detail=True, limit=0)
                      if r['symbol'] == symbol['name'] and r['kind'] == symbol['kind']]
        if len(result) != 1:
            raise ValueError('Ambiguous symbol: ' + symbol['name'])
        return result[0]

    def same_field(doc, node, field_id):
        if node.type == 'member_access_expression':
            if doc.text(node.child_by_field_name('expression')) != 'this':
                return False
            node = node.child_by_field_name('name')
        if not node or node.type != 'identifier':
            return False
        return at(doc, node, 'reference', 'Field')['id'] == field_id

    inits = [m for m in designer_members if m.type == 'method_declaration' and
             designer.text(m.child_by_field_name('name')).removeprefix('@') == 'InitializeComponent' and
             empty_args(m, designer, 'parameters') and m.child_by_field_name('body') and
             m.child_by_field_name('body').type == 'block']
    if len(inits) != 1:
        raise ValueError('Expected one designer InitializeComponent body.')
    init = inits[0]
    if any(n.type in ('return_statement', 'goto_statement') for n in descendants(init.child_by_field_name('body'))):
        raise ValueError('InitializeComponent contains early control flow.')
    init_symbol = at(designer, init.child_by_field_name('name'), 'declaration', 'Method')
    constructors = [(doc, m) for doc, members in ((code, code_members), (designer, designer_members))
                    for m in members if m.type == 'constructor_declaration' and
                    not any(doc.text(c) == 'static' for c in children(m, 'modifier'))]
    if len(constructors) != 1 or constructors[0][0] is not code:
        raise ValueError('Expected one code constructor.')
    constructor = constructors[0][1]
    body = constructor.child_by_field_name('body')
    if (not empty_args(constructor, code, 'parameters') or not body or body.type != 'block' or
            any(c.type == 'constructor_initializer' for c in children(constructor))):
        raise ValueError('Expected a parameterless constructor without chaining.')
    statements = children(body)
    if len(statements) < 3 or any(s.type != 'expression_statement' for s in statements):
        raise ValueError('Constructor setup must contain only expression statements.')
    if any(n.type == 'comment' and statements[0].end_byte <= n.start_byte < statements[-1].end_byte
           for n in body.named_children):
        raise ValueError('Comments in the moved setup require review.')
    expressions = [children(s)[0] for s in statements]
    first = expressions[0]
    function = first.child_by_field_name('function')
    if (first.type != 'invocation_expression' or not function or function.type != 'identifier' or
            code.text(function).removeprefix('@') != 'InitializeComponent' or
            not empty_args(first, code, 'arguments') or
            at(code, function, 'reference', 'Method')['id'] != init_symbol['id']):
        raise ValueError('Constructor must start with the designer InitializeComponent.')
    creation = expressions[1]
    right = creation.child_by_field_name('right')
    left = creation.child_by_field_name('left')
    if (creation.type != 'assignment_expression' or code.text(creation.child_by_field_name('operator')) != '=' or
            not right or right.type not in ('object_creation_expression', 'implicit_object_creation_expression') or
            not empty_args(right, code, 'arguments') or any(c.type == 'initializer_expression' for c in children(right))):
        raise ValueError('Expected a parameterless control creation.')
    field_name_node = left.child_by_field_name('name') if left.type == 'member_access_expression' else left
    field_symbol = at(code, field_name_node, 'reference', 'Field')
    field_id = field_symbol['id']
    if not field_id or not same_field(code, left, field_id) or field_symbol['type'] != form:
        raise ValueError('Expected a field on the form.')
    field_info = details(field_symbol)
    if 'Private' not in field_info['flags'] or 'Static' in field_info['flags']:
        raise ValueError('Expected a private instance field.')
    created = at(code, right, 'reference', 'Method')['type']
    if not NAME.fullmatch(created) or not is_control(created) or field_info['value_type'].removesuffix('?') != created:
        raise ValueError('Field and created control types must match.')
    fields = []
    for member in code_members:
        if member.type != 'field_declaration':
            continue
        variables = next((c for c in children(member, 'variable_declaration')), None)
        if not variables:
            continue
        for variable in children(variables, 'variable_declarator'):
            name = variable.child_by_field_name('name')
            if name and code.text(name) == code.text(field_name_node):
                fields.append((member, variables, variable, name))
    if len(fields) != 1:
        raise ValueError('Field declaration must be in the code file.')
    field, variables, variable, field_name = fields[0]
    if (len(children(variables, 'variable_declarator')) != 1 or len(children(variable)) != 1 or
            any(c.type == 'attribute_list' for c in children(field)) or
            any(code.text(c) != 'private' for c in children(field, 'modifier')) or
            at(code, field_name, 'declaration', 'Field')['id'] != field_id):
        raise ValueError('Field must be a single private declaration without an initializer.')

    identifier = code.text(field_name)
    moved = [f'this.{identifier} = new global::{created}();']
    added = False
    for expression in expressions[2:]:
        if added:
            raise ValueError('Controls.Add must be the last statement.')
        if expression.type == 'assignment_expression' and code.text(expression.child_by_field_name('operator')) == '=':
            prop = expression.child_by_field_name('left')
            value = expression.child_by_field_name('right')
            if prop.type != 'member_access_expression' or not same_field(code, prop.child_by_field_name('expression'), field_id):
                raise ValueError('Property assignment must target the moved field.')
            prop_name = prop.child_by_field_name('name')
            prop_symbol = at(code, prop_name, 'reference', 'Property')
            literal = value.type in LITERALS or (value.type == 'prefix_unary_expression' and
                      code.text(value)[:1] in ('+', '-') and len(children(value)) == 1 and
                      children(value)[0].type in LITERALS)
            if 'Static' in details(prop_symbol)['flags'] or not literal:
                raise ValueError('Only instance properties with literal values can move.')
            moved.append(f'this.{identifier}.{code.text(prop_name)} = {code.text(value)};')
            continue
        if expression.type == 'invocation_expression':
            access = expression.child_by_field_name('function')
            args = expression.child_by_field_name('arguments')
            arguments = children(args) if args else []
            if not access or access.type != 'member_access_expression' or len(arguments) != 1:
                raise ValueError('Expected Controls.Add with one field argument.')
            add_name = access.child_by_field_name('name')
            receiver = access.child_by_field_name('expression')
            if receiver.type == 'member_access_expression':
                if code.text(receiver.child_by_field_name('expression')) != 'this':
                    raise ValueError('Controls receiver must be this.')
                receiver = receiver.child_by_field_name('name')
            if (code.text(add_name) != 'Add' or code.text(receiver) != 'Controls' or
                    at(code, receiver, 'reference', 'Property')['type'] != CONTROL or
                    at(code, add_name, 'reference', 'Method')['kind'] != 'Method' or
                    len(children(arguments[0])) != 1 or
                    not same_field(code, children(arguments[0])[0], field_id)):
                raise ValueError('Controls.Add must use the form control field.')
            moved.append(f'this.Controls.Add(this.{identifier});')
            added = True
            continue
        raise ValueError('Setup contains an operation requiring review.')
    if not added:
        raise ValueError('Control must be added to Controls.')

    removals = sorted([code.whole_line(s) for s in statements[1:]] + [code.whole_line(field)])
    if any(a[1] > b[0] for a, b in zip(removals, removals[1:])):
        raise ValueError('Overlapping source changes.')
    code_after = code.raw
    for start, end in reversed(removals):
        code_after = code_after[:start] + code_after[end:]
    init_pos, init_indent = designer.closing_line(init.child_by_field_name('body'))
    class_pos, class_indent = designer.closing_line(designer_class.child_by_field_name('body'))
    insertions = [(init_pos, b''.join(init_indent + s.encode('utf-8') + designer.newline for s in moved)),
                  (class_pos, class_indent + f'private global::{created} {identifier};'.encode('utf-8') + designer.newline)]
    designer_after = designer.raw
    for pos, content in sorted(insertions, reverse=True):
        designer_after = designer_after[:pos] + content + designer_after[pos:]
    return [(code, code_after), (designer, designer_after)], moved


def fingerprint(files):
    manifest = [(doc.file, digest(doc.raw), digest(after)) for doc, after in files]
    return digest(json.dumps(manifest, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))


def validate(project, files, validator, compilation_fingerprint):
    plan = {'CompilationFingerprint': compilation_fingerprint,
            'Files': [{'Path': os.path.relpath(doc.path, project.parent).replace('\\', '/'),
                       'Before': digest(doc.raw), 'After': base64.b64encode(after).decode('ascii')}
                      for doc, after in files]}
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'plan.json'
        path.write_text(json.dumps(plan), encoding='utf-8')
        result = subprocess.run(['dotnet', str(validator), str(project), 'designer-validate', '--plan', str(path)],
                                text=True, capture_output=True)
        if result.returncode or not json.loads(result.stdout).get('Valid'):
            raise ValueError('Compiler validation failed: ' + (result.stderr or result.stdout).strip())


def apply(files):
    staged, written = {}, []
    try:
        for doc, after in files:
            if doc.path.resolve() != doc.path or doc.path.read_bytes() != doc.raw:
                raise ValueError('Source changed: ' + doc.file)
            with tempfile.NamedTemporaryFile(dir=doc.path.parent, delete=False) as temp:
                staged[doc.path] = Path(temp.name)
                temp.write(after)
            shutil.copymode(doc.path, staged[doc.path])
        for doc, after in files:
            if doc.path.resolve() != doc.path or doc.path.read_bytes() != doc.raw:
                raise ValueError('Source changed: ' + doc.file)
            os.replace(staged[doc.path], doc.path)
            written.append((doc, after))
    except (OSError, ValueError, KeyboardInterrupt) as error:
        failed = []
        for doc, after in reversed(written):
            restore = None
            try:
                if doc.path.resolve() != doc.path or doc.path.read_bytes() != after:
                    failed.append(doc.file)
                    continue
                with tempfile.NamedTemporaryFile(dir=doc.path.parent, delete=False) as temp:
                    restore = Path(temp.name)
                    temp.write(doc.raw)
                shutil.copymode(doc.path, restore)
                os.replace(restore, doc.path)
            except OSError:
                failed.append(doc.file)
            finally:
                if restore:
                    restore.unlink(missing_ok=True)
        if failed:
            raise ValueError('Rollback incomplete; inspect: ' + ', '.join(failed)) from error
        raise
    finally:
        for path in staged.values():
            path.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--index', type=Path, required=True)
    parser.add_argument('--form', required=True)
    parser.add_argument('--validator-dll', type=Path, default=os.environ.get('XANYLIZER_VALIDATOR_DLL'))
    parser.add_argument('--apply', metavar='SHA256')
    args = parser.parse_args()
    try:
        if not args.validator_dll:
            raise ValueError('Provide --validator-dll or run through Xanylizer.')
        project = args.project.resolve()
        index = Index(args.index)
        files, statements = plan_move(project, args.evaluated, index, args.form)
        token = fingerprint(files)
        if args.apply is not None and args.apply.lower() != token:
            raise ValueError('Preview hash changed. Run preview again.')
        validate(project, files, args.validator_dll.resolve(), index.data.get('CompilationFingerprint'))
        semantic_index_root(index)
        if args.apply is not None:
            apply(files)
        print(json.dumps({'Preview': args.apply is None, 'SHA256': token,
                          'Files': [os.path.relpath(d.path, project.parent).replace('\\', '/') for d, _ in files],
                          'Statements': statements}, ensure_ascii=False))
    except (ImportError, OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Designer move failed: ' + str(error) + '\n')
