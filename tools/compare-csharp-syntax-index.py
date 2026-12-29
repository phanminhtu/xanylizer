"""Compare inferred Python C# invocation edges with a fresh Roslyn index."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from query_index import Index


def compare_indexes(syntax_path, roslyn_path, limit=20):
    if limit < 0:
        raise ValueError('Limit must be non-negative.')
    syntax, roslyn = Index(syntax_path), Index(roslyn_path)
    if syntax.data.get('Engine') != 'PythonTreeSitter' or roslyn.data.get('Engine') != 'Roslyn':
        raise ValueError('Expected PythonTreeSitter and Roslyn indexes.')
    if not syntax.query('status')['fresh'] or not roslyn.query('status')['fresh']:
        raise ValueError('Both indexes must be fresh.')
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
    for owner, shard in shards(roslyn):
        for target, file_id, line, column, _, kind in shard['References']:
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

    counts, examples = Counter(), []
    for owner, shard in shards(syntax):
        for target, file_id, line, column, _, kind in shard['References']:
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
                examples.append({'owner': owner, 'file': file, 'line': line, 'column': column, 'status': status})
    missed = set(expected) - matched
    return {'counts': dict(counts), 'examples': examples,
            'recall': {'roslyn_positions': len(expected), 'matched_positions': len(matched),
                       'missed_positions': len(missed),
                       'excluded_non_source_targets': excluded,
                       'ratio': len(matched) / len(expected) if expected else None,
                       'examples': [list(key) for key in sorted(missed)[:limit or None]]},
            'scope': 'Source-declared method invocation positions. Unsupported forms count as missed.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('syntax', type=Path)
    parser.add_argument('roslyn', type=Path)
    parser.add_argument('--limit', type=int, default=20)
    args = parser.parse_args()
    try:
        result = compare_indexes(args.syntax, args.roslyn, args.limit)
    except (OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Comparison failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(not result['counts'] or any(k != 'matched' for k in result['counts'])))
