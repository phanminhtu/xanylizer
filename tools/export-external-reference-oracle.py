"""Export declarationless Roslyn method/property positions, without reading C# source.

A declarationless target is NOT proof of an external assembly identity. This
report keeps source/compiler-artifact and ambiguous targets out of the
external-owner candidate bucket, with an optional CLR owner metadata check.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from query_index import Index


OPERATIONS = {'Invocation', 'Read', 'Write', 'ReadWrite'}
# Handles simple top-level CLR type spellings and Roslyn generic definitions;
# intentionally rejects constructed/nested generic, tuple and anonymous owners.
OWNER = re.compile(r'^(?P<name>[^\W\d]\w*(?:\.[^\W\d]\w*)*)(?:<(?P<slots>[^<>]+)>)?$', re.UNICODE)


CLR_ALIASES = {'object': 'System.Object', 'string': 'System.String', 'bool': 'System.Boolean',
               'byte': 'System.Byte', 'sbyte': 'System.SByte', 'short': 'System.Int16', 'ushort': 'System.UInt16',
               'int': 'System.Int32', 'uint': 'System.UInt32', 'long': 'System.Int64', 'ulong': 'System.UInt64',
               'char': 'System.Char', 'float': 'System.Single', 'double': 'System.Double', 'decimal': 'System.Decimal'}


def metadata_owner(owner):
    if owner in CLR_ALIASES:
        return CLR_ALIASES[owner]
    match = OWNER.fullmatch(owner)
    if not match:
        return None
    slots = match['slots']
    if slots is None:
        return match['name']
    values = [value.strip() for value in slots.split(',')]
    if len(values) != len(set(values)) or not all(re.fullmatch(r'[^\W\d]\w*', v) for v in values):
        return None
    return match['name'] + chr(96) + str(len(values))


def member_stem(owner, name, kind):
    compact = name if name.startswith('.') else name.removeprefix(owner)
    if not compact.startswith('.'):
        return None
    stem = compact[1:].split('(', 1)[0].split('<', 1)[0].split('[', 1)[0]
    if kind == 'Property' and stem == 'this':
        return 'Item'
    if kind == 'Method' and stem == owner.rsplit('.', 1)[-1].split('<', 1)[0]:
        return '.ctor'
    return stem if re.fullmatch(r'[^\W\d]\w*', stem) else None


def shard(index, entry):
    path = (index.path.parent / entry[1]).resolve()
    if not path.is_relative_to(index.path.parent):
        raise ValueError('Shard outside index root.')
    result = index.verified_shard(path, entry[5])
    if result['Type'] != entry[0]:
        raise ValueError('Shard owner mismatch.')
    return result


def candidate_join(path, index, positions):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        meta = {k: json.loads(v) for k,v in db.execute('SELECT key,value FROM meta')}
        if (meta.get('model') != 'PythonStructuralCandidates' or not meta.get('complete') or
                meta.get('index_digest') != index.manifest_digest or
                meta.get('source_commit') != index.data.get('SourceCommit') or
                meta.get('source_fingerprint') != index.data.get('SourceFingerprint')):
            raise ValueError('Candidate DB does not describe exact Python snapshot.')
        return {position: sorted({(status, form or '', expression or '') for status,form,expression in
                   db.execute('SELECT binding_status,form,expression_kind FROM candidates '
                              'WHERE file=? AND line=? AND column_no=? AND operation=?', position)})
                for position in positions}


def export(roslyn_path, python_path, candidate_path=None, reference_evidence=None):
    roslyn, python = Index(roslyn_path), Index(python_path)
    rd, pd = roslyn.data, python.data
    if (rd.get('Format') != 2 or pd.get('Format') != 2 or
            rd.get('Engine') != 'Roslyn' or rd.get('AnalysisLevel') != 'Semantic' or
            rd.get('CompilerErrors') or rd.get('WorkspaceDiagnostics') or rd.get('IsDirty') or pd.get('IsDirty') or
            pd.get('Engine') != 'PythonTreeSitter' or
            not pd.get('SourceFingerprint') or not pd.get('SourceCommit') or
            any(rd.get(key) != pd.get(key) for key in ('Project', 'SourceCommit', 'SourceFingerprint'))):
        raise ValueError('Clean matching V2 Roslyn/Python snapshots required.')
    sources = set(pd.get('PythonSyntaxSources', ()))
    if not sources:
        raise ValueError('Verified Python Compile projection required.')
    normalize = lambda p: p.replace('\\', '/')
    sources = {normalize(path) for path in sources}
    options = rd.get('CSharpOptions')
    if (not options or options.get('UnmappedTrees') != 0 or
            {normalize(row['Path']) for row in options['Sources']} != sources or
            set(pd.get('PythonDefineConstants', ())) != set(options['PreprocessorSymbols'])):
        raise ValueError('Compiler file list or preprocessor symbols do not match.')
    implicit = rd.get('Flags', {}).get('Implicit')
    if type(implicit) is not int or implicit <= 0:
        raise ValueError('Roslyn implicit declaration flag is required.')
    source_owners = set(python.type_entries)
    source_owners.update(entry[0] for entry in rd['Types'] if len(entry) > 8 and entry[8])
    source_metadata = {metadata_owner(owner) or owner for owner in source_owners}
    rows, excluded = {}, Counter()
    for entry in rd['Types']:
        owner = entry[0]
        data = shard(roslyn, entry)
        members, files = data['Members'], data['Files']
        local_source = (owner in source_owners or (metadata_owner(owner) or owner) in source_metadata or
                        any(row[1] == 'NamedType' and row[2] for row in members))
        display_counts = Counter((row[0], row[1]) for row in members)
        for target, fid, line, column, _, kid in data['References']:
            if target is None or target < 0:
                continue # target-copy only; foreign caller duplicate
            member = members[target]
            operation = rd['Kinds'][kid]
            kind = member[1]
            if kind not in ('Method', 'Property'):
                continue
            if operation not in OPERATIONS:
                excluded['unsupported_operation_rows'] += 1
                if local_source and member[4] & implicit:
                    excluded['unsupported_source_implicit_rows'] += 1
                continue
            file = normalize(files[fid])
            if file not in sources:
                excluded['outside_compile_rows'] += 1
                continue
            if member[2] or len(member) > 9 and member[9]:
                excluded['source_implicit_declared_rows' if local_source and member[4] & implicit else 'declared_target_rows'] += 1
                continue
            signature = owner + member[0] if member[0].startswith('.') else member[0]
            key = file, line, column, operation, owner, target
            status = ('source_owner_artifact' if local_source else 'implicit_artifact' if member[4] & implicit else
                      'ambiguous_display' if display_counts[(member[0], kind)] != 1 else
                      'uncertain_owner' if metadata_owner(owner) is None else 'external_owner_candidate')
            rows[key] = {'file': file, 'line': line, 'column': column, 'operation': operation,
                         'owner': owner, 'signature': signature, 'kind': kind,
                         'snapshot_symbol_id': owner + '#' + str(target), 'classification': status,
                         'metadata_owner': metadata_owner(owner), 'member_stem': member_stem(owner, member[0], kind)}
    # Optional CLI evidence verifies only owner/name presence from the exact
    # Python reference binaries, NOT Roslyn assembly identity or full signature.
    reference_status = 'not_requested'
    if reference_evidence:
        from csharp_assembly_types import reference_types
        evidence = json.loads(Path(reference_evidence).read_text(encoding='utf-8-sig'))
        project = Path(evidence['Properties']['MSBuildProjectFullPath'])
        if project.name != pd['Project']:
            raise ValueError('Reference evidence project differs.')
        names = {row['member_stem'] for row in rows.values() if row['member_stem']}
        refs, hashes = reference_types(evidence['Items'].get('ReferencePath', ()), project, names)
        expected = pd.get('ReferenceAssemblies', {})
        if expected and hashes == expected:
            reference_status = 'python_reference_hashes_verified'
            for row in rows.values():
                if row['classification'] != 'external_owner_candidate':
                    continue
                info = refs.get(row['metadata_owner'])
                if info and row['member_stem'] in info[2]:
                    row['classification'] = 'cli_owner_and_member_name_verified'
        else:
            reference_status = 'unavailable_or_hash_mismatch'
    positions = {(r['file'],r['line'],r['column'],r['operation']) for r in rows.values()}
    joins = candidate_join(candidate_path, python, positions) if candidate_path else None
    for row in rows.values():
        if joins is not None:
            key = row['file'],row['line'],row['column'],row['operation']
            row['candidate_evidence'] = joins[key]
    output = sorted(rows.values(), key=lambda r: (r['file'],r['line'],r['column'],r['operation'],r['owner'],r['snapshot_symbol_id']))
    group_positions, group_targets = defaultdict(set), defaultdict(set)
    for row in output:
        status = row['classification']
        key = row['file'],row['line'],row['column'],row['operation']
        group_positions[status].add(key)
        group_targets[status].add(row['snapshot_symbol_id'])
    external_like = [row for row in output if row['classification'] in
                     ('external_owner_candidate', 'cli_owner_and_member_name_verified')]
    external_like_positions = {(r['file'], r['line'], r['column'], r['operation'], r['kind'])
                               for r in external_like}
    # Position-only counts de-duplicate coordinates; full rows retain each
    # distinct target (including same-display ambiguity).
    return {'schema': 1, 'scope': 'Roslyn declarationless method/property targets in matching Python Compile list; not full external-symbol identity or recall.',
            'identity_limit': 'V2 lacks assembly identity. Verified CLI owner/name presence is not verified Roslyn member identity. Source artifacts and ambiguous/unknown owners are separate.',
            'source_commit': pd['SourceCommit'], 'source_fingerprint': pd['SourceFingerprint'],
            'roslyn_manifest_sha256': roslyn.manifest_digest, 'python_manifest_sha256': python.manifest_digest,
            'roslyn_compilation_fingerprint': rd.get('CompilationFingerprint'),
            'reference_evidence': reference_status, 'candidate_join': joins is not None,
            'distinct_positions': len(positions), 'distinct_position_targets': len(output),
            'positions_by_operation': dict(Counter(p[3] for p in positions)),
            'positions_by_kind_operation': dict(Counter(kind + ':' + operation for _,_,_,operation,kind in
                {(r['file'],r['line'],r['column'],r['operation'],r['kind']) for r in output})),
            'external_owner_candidate_positions': len({p[:4] for p in external_like_positions}),
            'external_owner_candidate_positions_by_kind_operation': dict(Counter(
                kind + ':' + operation for _,_,_,operation,kind in external_like_positions)),
            'classification': {k: {'positions': len(v), 'targets':len(group_targets[k])} for k,v in sorted(group_positions.items())},
            'excluded_rows': dict(excluded), 'rows': output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--roslyn-index', required=True)
    parser.add_argument('--python-index', required=True)
    parser.add_argument('--candidates')
    parser.add_argument('--reference-evidence', help='Optional existing MSBuild JSON; read referenced CLI metadata only')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    result = export(args.roslyn_index, args.python_index, args.candidates, args.reference_evidence)
    # Never overwrite an index, source file or an earlier report.
    with Path(args.output).open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(json.dumps({k:v for k,v in result.items() if k != 'rows'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
