"""Compare inferred Python C# invocation edges with a fresh Roslyn index."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from query_index import Index


def verified_misses(index, missed):
    """Read only source files containing missed positions and verify their hashes."""
    from csharp_syntax import parse_source, source_position

    root = (index.path.parent / index.data['SourceRoot']).resolve()
    by_file = {}
    for file, line, column, *_ in missed:
        by_file.setdefault(file, set()).add((line, column))
    for file, positions in by_file.items():
        path = (root / file).resolve()
        if not path.is_relative_to(root):
            raise ValueError('Source is outside the index root.')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != index.data['PythonSyntaxSources'][file]:
            raise ValueError('Source changed: ' + file)
        codec, tree = parse_source(raw)
        yield file, positions, raw, codec, tree, source_position


def classify_misses(index, missed):
    """Classify missed invocation positions by receiver form."""
    counts = Counter()
    for file, positions, raw, codec, tree, source_position in verified_misses(index, missed):
        forms, pending = {}, [tree.root_node]
        while pending:
            node = pending.pop()
            pending.extend(node.named_children)
            if node.type != 'invocation_expression':
                continue
            function = node.child_by_field_name('function')
            if not function:
                continue
            receiver = None
            if function.type == 'member_access_expression':
                receiver = function.child_by_field_name('expression')
                name = function.child_by_field_name('name')
            else:
                name = function
            if not name:
                continue
            generic = name.type == 'generic_name'
            if generic:
                name = next((c for c in name.named_children if c.type == 'identifier'), None)
            if not name or name.type != 'identifier':
                continue
            pos = source_position(raw, name, codec, file)
            form = 'unqualified' if not receiver else 'member_' + receiver.type
            forms[(pos['line'], pos['column'])] = form + ('_generic' if generic else '')
        counts.update(forms.get(position, 'other') for position in positions)
    return dict(counts)


def classify_access_misses(index, missed):
    """Classify missed field and property references by receiver form."""
    counts = Counter()
    for file, positions, raw, codec, tree, source_position in verified_misses(index, missed):
        forms, pending = {}, [tree.root_node]
        while pending:
            node = pending.pop()
            pending.extend(node.named_children)
            if node.type != 'identifier':
                continue
            parent = node.parent
            if parent and parent.type == 'member_access_expression' and parent.child_by_field_name('name') == node:
                receiver = parent.child_by_field_name('expression')
                form = 'member_' + receiver.type if receiver else 'other'
            else:
                form = 'unqualified'
            pos = source_position(raw, node, codec, file)
            forms[(pos['line'], pos['column'])] = form
        counts.update(forms.get(position, 'other') for position in positions)
    return dict(counts)


def ranked_targets(names, limit):
    """Sort equal counts by target name before truncating the report."""
    return sorted(names.items(), key=lambda item: (-item[1], item[0]))[:limit or None]


def summarize_targets(missed, targets, static_flag, limit):
    """Summarize the source members behind missed Roslyn positions."""
    names, kinds = Counter(), Counter()
    for position in missed:
        entries = targets.get(position, set())
        names.update({owner + (name if name.startswith('.') else '.' + name) for owner, name, _ in entries})
        kinds.update({('static' if flags & static_flag else 'instance')
                      if flags is not None and static_flag else 'unknown'
                      for _, _, flags in entries})
    return {'kinds': dict(kinds), 'names': ranked_targets(names, limit)}


def compare_indexes(syntax_path, roslyn_path, limit=20, classify=False, member_reads=False,
                    member_accesses=False, structural_output=None):
    if limit < 0:
        raise ValueError('Limit must be non-negative.')
    member_accesses = member_accesses or structural_output is not None
    syntax, roslyn = Index(syntax_path), Index(roslyn_path)
    if syntax.data.get('Engine') != 'PythonTreeSitter' or roslyn.data.get('Engine') != 'Roslyn':
        raise ValueError('Expected PythonTreeSitter and Roslyn indexes.')
    syntax_status, roslyn_status = syntax.query('status'), roslyn.query('status')
    if not syntax_status['fresh'] or not roslyn_status['fresh']:
        raise ValueError('Both indexes must be fresh. Python: ' + str(syntax_status['reasons']) +
                         '; Roslyn: ' + str(roslyn_status['reasons']))
    if roslyn.data.get('AnalysisLevel') != 'Semantic' or roslyn.data.get('CompilerErrors') or roslyn.data.get('WorkspaceDiagnostics'):
        raise ValueError('A clean semantic Roslyn index is required.')
    if (syntax.data['Project'] != roslyn.data['Project'] or
            syntax.data['SourceFingerprint'] != roslyn.data['SourceFingerprint']):
        raise ValueError('Indexes must describe the same project and Git tree.')
    def shards(index):
        for entry in index.data['Types']:
            path = (index.path.parent / entry[1]).resolve()
            if not path.is_relative_to(index.path.parent):
                raise ValueError('Shard is outside the index directory.')
            yield entry[0], index.verified_shard(path, entry[5])

    def declarations(shard, target):
        return frozenset((shard['Files'][f].replace('\\', '/'), line, column)
                         for f, line, column in shard['Members'][target][2])

    sources = set(syntax.data.get('PythonSyntaxSources', {}))
    expected, matched, excluded = {}, set(), 0
    extension_targets, invocation_targets, access_targets = {}, {}, {}
    extension_flag = roslyn.data.get('Flags', {}).get('Extension', 0)
    static_flag = roslyn.data.get('Flags', {}).get('Static', 0)

    def target_info(owner, member):
        return owner, member[0], member[4] if len(member) > 4 else None
    read_expected, read_matched, read_counts, read_examples = {}, set(), Counter(), []
    access_expected, access_matched, access_counts, access_examples = {}, set(), Counter(), []
    for owner, shard in shards(roslyn):
        for target, file_id, line, column, _, kind in shard['References']:
            if (member_accesses and target is not None and target >= 0 and
                    roslyn.data['Kinds'][kind] in ('Read', 'Write', 'ReadWrite') and
                    shard['Members'][target][1] in ('Field', 'Property')):
                file = shard['Files'][file_id].replace('\\', '/')
                decl = declarations(shard, target)
                if file in sources and any(d[0] in sources for d in decl):
                    key = file, line, column, roslyn.data['Kinds'][kind]
                    access_expected.setdefault(key, set()).add(decl)
                    access_targets.setdefault(key, set()).add(target_info(owner, shard['Members'][target]))
            if (member_reads and target is not None and target >= 0 and
                    roslyn.data['Kinds'][kind] == 'Read' and shard['Members'][target][1] in ('Field', 'Property')):
                file = shard['Files'][file_id].replace('\\', '/')
                decl = declarations(shard, target)
                if file in sources and any(d[0] in sources for d in decl):
                    read_expected.setdefault((file, line, column), set()).add(decl)
            if target is None or target < 0 or roslyn.data['Kinds'][kind] != 'Invocation':
                continue
            if shard['Members'][target][1] != 'Method':
                continue
            file = shard['Files'][file_id].replace('\\', '/')
            if sources and file not in sources:
                continue
            target_declarations = declarations(shard, target)
            if not target_declarations or sources and not any(d[0] in sources for d in target_declarations):
                excluded += 1
                continue
            key = file, line, column
            expected.setdefault(key, set()).add(target_declarations)
            invocation_targets.setdefault(key, set()).add(target_info(owner, shard['Members'][target]))
            if extension_flag and len(shard['Members'][target]) > 4 and shard['Members'][target][4] & extension_flag:
                extension_targets.setdefault(key, set()).add(owner + shard['Members'][target][0])

    counts, examples = Counter(), []
    for owner, shard in shards(syntax):
        for target, file_id, line, column, _, kind in shard['References']:
            if (member_accesses and target is not None and target >= 0 and
                    syntax.data['Kinds'][kind] in ('SyntaxRead', 'SyntaxWrite', 'SyntaxReadWrite')):
                key = (shard['Files'][file_id].replace('\\', '/'), line, column,
                       syntax.data['Kinds'][kind].removeprefix('Syntax'))
                actual, decl = access_expected.get(key, set()), declarations(shard, target)
                if any(decl & item for item in actual):
                    status = 'matched'
                    access_matched.add(key)
                else:
                    status = 'mismatched' if actual else 'unverified'
                access_counts[status] += 1
                if status != 'matched' and (not limit or len(access_examples) < limit):
                    access_examples.append({'owner': owner, 'position': key, 'status': status})
            if (member_reads and target is not None and target >= 0 and
                    syntax.data['Kinds'][kind] == 'SyntaxRead'):
                key = shard['Files'][file_id].replace('\\', '/'), line, column
                actual, decl = read_expected.get(key, set()), declarations(shard, target)
                if any(decl & item for item in actual):
                    status = 'matched'
                    read_matched.add(key)
                else:
                    status = 'mismatched' if actual else 'unverified'
                read_counts[status] += 1
                if status != 'matched' and (not limit or len(read_examples) < limit):
                    read_examples.append({'owner': owner, 'file': key[0], 'line': line, 'column': column, 'status': status})
            # Cross-type edges also appear in the caller shard. Compare the target copy.
            if target < 0 or syntax.data['Kinds'][kind] != 'SyntaxInvocation':
                continue
            file = shard['Files'][file_id].replace('\\', '/')
            key = file, line, column
            actual = expected.get(key, set())
            target_declarations = declarations(shard, target)
            if any(target_declarations & item for item in actual):
                status = 'matched'
                matched.add(key)
            else:
                status = 'mismatched' if actual else 'unverified'
            counts[status] += 1
            if status != 'matched' and (not limit or len(examples) < limit):
                examples.append({'owner': owner, 'file': file, 'line': line, 'column': column, 'status': status,
                                 'python_declarations': sorted(target_declarations),
                                 'roslyn_declarations': sorted(sorted(item) for item in actual)})
    missed = set(expected) - matched
    result = {'counts': dict(counts), 'examples': examples,
            'recall': {'roslyn_positions': len(expected), 'matched_positions': len(matched),
                       'missed_positions': len(missed),
                       'excluded_non_source_targets': excluded,
                       'ratio': len(matched) / len(expected) if expected else None,
                       'examples': [list(key) for key in sorted(missed)[:limit or None]]},
            'scope': 'Source-declared method invocation positions. Unsupported forms count as missed.'}
    if classify:
        result['recall']['missed_forms'] = classify_misses(syntax, missed)
        extension_misses = set(extension_targets) & missed
        names = Counter(name for key in extension_misses for name in extension_targets[key])
        result['recall']['extension_misses'] = {
            'positions': len(extension_misses), 'targets': ranked_targets(names, 20)}
        result['recall']['missed_targets'] = summarize_targets(missed, invocation_targets, static_flag, 20)
    if member_reads:
        result['member_reads'] = {'counts': dict(read_counts), 'examples': read_examples,
                                  'roslyn_positions': len(read_expected), 'matched_positions': len(read_matched),
                                  'missed_positions': len(set(read_expected) - read_matched)}
    if member_accesses:
        access_missed = set(access_expected) - access_matched
        result['member_accesses'] = {'counts': dict(access_counts), 'examples': access_examples,
                                    'roslyn_positions': len(access_expected), 'matched_positions': len(access_matched),
                                    'missed_positions': len(access_missed)}
        if classify:
            result['member_accesses']['missed_forms'] = classify_access_misses(syntax, access_missed)
            result['member_accesses']['missed_examples'] = [list(key) for key in sorted(access_missed)[:limit or None]]
            result['member_accesses']['missed_targets'] = summarize_targets(access_missed, access_targets, static_flag, 20)
    if structural_output is not None:
        from csharp_structural_index import build_structural_index, write_structural_index
        structure = build_structural_index(syntax, roslyn, missed, invocation_targets, access_missed, access_targets)
        write_structural_index(structural_output, structure)
        result['structural_index'] = {'path': str(structural_output), 'positions': len(structure['records']),
                                      'anchors': dict(Counter(row['anchor'] for row in structure['records']))}
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('syntax', type=Path)
    parser.add_argument('roslyn', type=Path)
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--classify-misses', action='store_true', help='Classify missed positions from verified source')
    parser.add_argument('--member-reads', action='store_true', help='Compare explicit field and property reads')
    parser.add_argument('--member-accesses', action='store_true', help='Compare explicit field and property accesses')
    parser.add_argument('--structure-output', type=Path, help='Write a new compact structural index of all missed positions')
    args = parser.parse_args()
    try:
        result = compare_indexes(args.syntax, args.roslyn, args.limit, args.classify_misses, args.member_reads,
                                 args.member_accesses, args.structure_output)
    except (OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Comparison failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    read_counts = result.get('member_reads', {}).get('counts', {})
    access_counts = result.get('member_accesses', {}).get('counts', {})
    raise SystemExit(int(not result['counts'] or any(k != 'matched' for k in result['counts']) or
                         any(k != 'matched' for k in read_counts) or any(k != 'matched' for k in access_counts)))
