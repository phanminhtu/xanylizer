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

from csharp_preprocessor import preprocess
from csharp_scalar_binding import scalar_arguments, scalar_signature, select_overload
from csharp_syntax import TYPE_KINDS, analyze, parse_source, source_position
from csharp_type_catalog import type_catalog

MEMBER_KINDS = {
    'method': 'Method', 'constructor': 'Method', 'destructor': 'Method',
    'operator': 'Method', 'conversion_operator': 'Method', 'property': 'Property',
    'indexer': 'Property', 'field': 'Field', 'event': 'Event', 'enum_member': 'Field',
}


def position(raw, codec, span):
    start = span['start_byte']
    prefix = raw[start - span['start_byte_column']:start].decode(codec)
    if span['start_line'] == 1:
        prefix = prefix.removeprefix('\ufeff')
    return span['start_line'], len(prefix.encode('utf-16-le')) // 2 + 1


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


def build_index(project, evaluated, replace=False):
    project = Path(project).resolve()
    root = project.parent
    output = root / 'analysis-out' / 'python-syntax'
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
    catalog = type_catalog(project, evaluated, configured=True)
    if not catalog['types'] or catalog['issues'] or any(t['conflict'] for t in catalog['types']):
        raise ValueError('Catalog contains issues or conflicting type declarations: ' +
                         json.dumps(catalog['issues'][:5], ensure_ascii=False))
    symbols = catalog['configuration']['define_constants']
    declarations, groups, sources, calls, signatures, fields = {}, {}, {}, [], {}, {}
    for row in catalog['types']:
        key = row['key']
        groups[key] = []
        for declaration in row['declarations']:
            declarations[(declaration['file'], declaration['start_byte'])] = key

    for entry in catalog['files']:
        file = entry['file']
        path = (root / file).resolve()
        if not path.is_relative_to(root):
            raise ValueError('Source is outside the project: ' + file)
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('Source changed: ' + file)
        sources[file] = entry['sha256']
        projected, _ = preprocess(raw, symbols)
        syntax = analyze(projected)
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
            name = '.' + d['name'].removeprefix('@')
            groups[owner].append((name, MEMBER_KINDS[d['kind']], file, *position(raw, codec, d['name_span'])))

        _, tree = parse_source(projected)
        aliases = {a.removeprefix('@') for a in re.findall(r'\busing\s+(@?\w+)\s*=', projected.decode(codec))}
        pending = [tree.root_node]
        while pending:
            node = pending.pop()
            pending.extend(node.named_children)
            if node.type == 'field_declaration':
                owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
                declaration = next((c for c in node.named_children if c.type == 'variable_declaration'), None)
                if owners and declaration:
                    owner = min(owners)[1]
                    kind = declaration.child_by_field_name('type')
                    spelling = projected[kind.start_byte:kind.end_byte].decode(codec) if kind else ''
                    target = spelling.removeprefix('global::') if re.fullmatch(
                        r'global::[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', spelling) else None
                    if any(projected[c.start_byte:c.end_byte].decode(codec) in ('static', 'const', 'fixed')
                           for c in node.named_children if c.type == 'modifier'):
                        target = None
                    for variable in declaration.named_children:
                        if variable.type != 'variable_declarator':
                            continue
                        name = variable.child_by_field_name('name')
                        if name:
                            key = (owner, projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@'))
                            fields[key] = target if key not in fields else None
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
                if name and owners:
                    at = source_position(raw, name, codec, file)
                    signatures[(min(owners)[1], file, at['line'], at['column'])] = scalar_signature(node, projected, codec)
            if node.type != 'invocation_expression':
                continue
            function = node.child_by_field_name('function')
            if not function or function.type != 'member_access_expression':
                continue
            receiver = function.child_by_field_name('expression')
            name = function.child_by_field_name('name')
            if not receiver or not name or name.type != 'identifier' or receiver.type not in (
                    'this', 'identifier', 'member_access_expression'):
                continue
            parent = node.parent
            while parent and parent.type not in ('method_declaration', 'constructor_declaration',
                    'local_function_statement', 'lambda_expression', 'anonymous_method_expression',
                    'property_declaration', 'accessor_declaration'):
                parent = parent.parent
            if not parent or parent.type not in ('method_declaration', 'constructor_declaration'):
                continue
            member = parent.child_by_field_name('name')
            owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
            if not member or not owners:
                continue
            owner = min(owners)[1]
            target_owner = owner
            if receiver.type == 'member_access_expression':
                instance = receiver.child_by_field_name('expression')
                field = receiver.child_by_field_name('name')
                if not instance or instance.type != 'this' or not field or field.type != 'identifier':
                    continue
                target_owner = (owner, projected[field.start_byte:field.end_byte].decode(codec).removeprefix('@'))
            elif receiver.type == 'identifier':
                receiver_name = projected[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
                parameters = parent.child_by_field_name('parameters')
                parameter = next((p for p in parameters.named_children if p.type == 'parameter' and
                                  p.child_by_field_name('name') and
                                  projected[p.child_by_field_name('name').start_byte:p.child_by_field_name('name').end_byte]
                                  .decode(codec).removeprefix('@') == receiver_name), None) if parameters else None
                type_node = parameter.child_by_field_name('type') if parameter else None
                spelling = projected[type_node.start_byte:type_node.end_byte].decode(codec) if type_node else ''
                if not re.fullmatch(r'(?:global::)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', spelling):
                    continue
                if spelling.startswith('global::'):
                    target_owner = spelling.removeprefix('global::')
                elif '.' not in spelling:
                    namespace = owner.split('+')[0].rpartition('.')[0]
                    target_owner = (namespace + '.' if namespace else '') + spelling
                    # Aliases and nested types can change the meaning of a short name.
                    current, type_parameters = parent, set()
                    while current:
                        parameter_list = next((c for c in current.named_children if c.type == 'type_parameter_list'), None)
                        if parameter_list:
                            for item in parameter_list.named_children:
                                parameter_name = item.child_by_field_name('name')
                                if parameter_name:
                                    type_parameters.add(projected[parameter_name.start_byte:parameter_name.end_byte]
                                                        .decode(codec).removeprefix('@'))
                        current = current.parent
                    if spelling in aliases or spelling in type_parameters or any(
                            key.endswith('+' + spelling) for _, _, key in types):
                        continue
                else:
                    continue
                if target_owner not in groups or '`' in target_owner or '+' in target_owner or target_owner.startswith('file:'):
                    continue
            target = '.' + projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
            at = source_position(raw, name, codec, file)
            enclosing = source_position(raw, member, codec, file)
            calls.append((target_owner, target, owner, file, at['line'], at['column'],
                          enclosing['line'], enclosing['column'], scalar_arguments(node, parent, projected, codec)))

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
                    methods.setdefault((owner, name), []).append(i)
        edges = []
        for target_owner, target, owner, file, line, column, enclosing_line, enclosing_column, arguments in calls:
            if isinstance(target_owner, tuple):
                target_owner = fields.get(target_owner)
                if target_owner not in groups or '`' in target_owner or '+' in target_owner:
                    continue
            targets = methods.get((target_owner, target), [])
            enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
            target_id = select_overload(arguments, targets, {
                i: signatures.get((target_owner, rows_by_owner[target_owner][i][2],
                                   rows_by_owner[target_owner][i][3], rows_by_owner[target_owner][i][4]))
                for i in targets})
            if target_id is not None and enclosing is not None:
                edges.append((target_owner, target_id, owner, enclosing, file, line, column))
        edge_groups = {owner: [] for owner in groups}
        for edge in edges:
            target_owner, _, owner, *_ = edge
            edge_groups[target_owner].append(edge)
            if owner != target_owner:
                edge_groups[owner].append(edge)
        filenames = set()
        for owner, rows in rows_by_owner.items():
            edges_here = edge_groups[owner]
            files = sorted({r[2] for r in rows} | {edge[4] for edge in edges_here})
            file_ids = {file: i for i, file in enumerate(files)}
            members = []
            for name, kind, file, line, column in rows:
                counts[kind] += 1
                members.append([name, kind, [[file_ids[file], line, column]], None, 0, None, None, [], None])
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
                                 endpoint(source_owner, source), 0]
                                for target_owner, target, source_owner, source, file, line, column in edges_here)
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
            'Scope': 'Evaluated Compile list and DefineConstants. Named declarations and restricted scalar overload, this-qualified and typed-parameter invocation candidates. No full semantic binding or inheritance.',
            'CompilerErrors': [], 'WorkspaceDiagnostics': [], 'UnresolvedCandidates': 0,
            'PythonSyntaxSources': sources, 'CompileListVerified': False,
            'Kinds': ['SyntaxInvocation'], 'Flags': {}, 'SymbolKinds': dict(counts), 'FileCount': len(sources),
            'SymbolCount': sum(counts.values()), 'ReferenceCount': reference_count, 'Types': entries,
        }
        (folder / 'index.json').write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        # Reject changes observed while indexing before publishing the new directory.
        if git('rev-parse', 'HEAD') != commit or any(
                hashlib.sha256((root / file).read_bytes()).hexdigest() != digest for file, digest in sources.items()):
            raise ValueError('Source changed during indexing.')
        lock = output.parent / '.python-syntax.lock'
        with lock.open('x') as handle:
            handle.write(str(os.getpid()))
        try:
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
    return output / 'index.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--replace', action='store_true', help='Replace a verified previous Python syntax index')
    args = parser.parse_args()
    try:
        print(build_index(args.project, args.evaluated, args.replace))
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Syntax index failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
