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
    counts, examples, declarations = Counter(), [], {}
    for entry in syntax.data['Types']:
        path = (syntax.path.parent / entry[1]).resolve()
        if not path.is_relative_to(syntax.path.parent):
            raise ValueError('Syntax shard is outside the index directory.')
        shard = syntax.verified_shard(path, entry[5])
        for target, file_id, line, column, _, kind in shard['References']:
            # Cross-type edges also appear in the caller shard. Compare the target copy.
            if target < 0 or syntax.data['Kinds'][kind] != 'SyntaxInvocation':
                continue
            file = shard['Files'][file_id]
            expected = {(shard['Files'][f], ln, col) for f, ln, col in shard['Members'][target][2]}
            try:
                refs = [r['symbol'] for r in roslyn.at(entry[0], file, line, column, limit=0)['items']
                        if r['relation'] == 'reference' and r['kind'] == 'Invocation'
                        and r['symbol'] and r['symbol']['kind'] == 'Method']
            except ValueError:
                refs = []
            ids = {r['id'] for r in refs}
            if len(ids) != 1 or None in ids:
                status = 'unverified'
            else:
                symbol_id = ids.pop()
                if symbol_id not in declarations:
                    declarations[symbol_id] = {tuple(p) for row in roslyn.query('symbol', symbol_id, limit=0)
                                               for p in row['declarations']}
                actual = declarations[symbol_id]
                status = 'matched' if expected & actual else 'mismatched' if actual else 'unverified'
            counts[status] += 1
            if status != 'matched' and (not limit or len(examples) < limit):
                examples.append({'owner': entry[0], 'file': file, 'line': line, 'column': column, 'status': status})
    return {'counts': dict(counts), 'examples': examples, 'scope': 'Emitted syntax invocation edges only; recall is not measured.'}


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
