"""Compare base-list name candidates with a V2 Roslyn manifest."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from csharp_type_uses import type_uses


IMPLICIT_BASES = {'object', 'System.Object', 'System.ValueType', 'System.Enum', 'System.MulticastDelegate'}


def compare_bases(usage, manifest, target, use_hints=False):
    if manifest.get('Format') != 2 or 'TypeNames' not in manifest:
        raise ValueError('A V2 index with TypeNames is required.')
    entry = next((row for row in manifest['Types'] if row[0] == target), None)
    if not entry:
        raise ValueError('Use an exact indexed type name.')
    if any(c in target for c in ('<', '`', '+')):
        raise ValueError('Generic and nested type names require a separate comparison.')
    if target not in usage['type_keys']:
        raise ValueError('Target is missing or conflicting in the source catalog.')
    names = manifest['TypeNames']
    expected = {names[i] for i in entry[3]}
    if entry[2] is not None and names[entry[2]] not in IMPLICIT_BASES:
        expected.add(names[entry[2]])
    if any('<' in name or '`' in name for name in expected):
        raise ValueError('Generic base names require a separate comparison.')
    rows = [row for row in usage['uses'] if row['owner'] == target and row['role'] == 'base']
    observed = {row['candidates'][0] for row in rows if len(row['candidates']) == 1}
    uncertain = [row for row in rows if len(row['candidates']) != 1 or row['preprocessor_present']]
    result = {'type': target, 'source_commit': manifest.get('SourceCommit'),
            'expected': sorted(expected), 'candidate_names': sorted(observed),
            'missing': sorted(expected - observed), 'extra': sorted(observed - expected),
            'uncertain': uncertain, 'preprocessor_present': target in usage.get('preprocessor_types', ()),
            'issues': usage['issues'], 'freshness_verified': False,
            'note': 'Name comparison only. Implicit framework bases are omitted. Binding is unverified.'}
    if use_hints:
        hints, names = [], set()
        for row in rows:
            if 'alias_hint' in row:
                source, candidates = 'alias', row['alias_hint']['candidates']
            elif row.get('scope_hints'):
                source, candidates = 'scope', row['scope_hints'][0]['candidates']
            else:
                source, candidates = 'name', row['candidates']
            status = ('unresolved' if len(candidates) != 1 else
                      'in_expected' if candidates[0] in expected else 'outside_expected')
            if len(candidates) == 1:
                names.add(candidates[0])
            hints.append({'file': row.get('file'), 'line': row.get('line'), 'source': source,
                          'candidates': candidates, 'status': status})
        result['hint_evaluation'] = {'rows': hints, 'missing_names': sorted(expected - names),
                                     'extra_names': sorted(names - expected), 'binding_verified': False}
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('index', type=Path)
    parser.add_argument('type')
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--configured', action='store_true')
    parser.add_argument('--aliases', action='store_true')
    parser.add_argument('--scopes', action='store_true')
    parser.add_argument('--compiler-options', action='store_true', help='Use this index for compiler symbols and source hashes')
    args = parser.parse_args()
    try:
        manifest = json.loads(args.index.read_text(encoding='utf-8-sig'))
        usage = type_uses(args.project, args.evaluated, args.root, include_types=True,
                          configured=args.configured, aliases=args.aliases, scopes=args.scopes,
                          index=args.index if args.compiler_options else None)
        result = compare_bases(usage, manifest, args.type, args.aliases or args.scopes)
    except (ImportError, OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Comparison failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    hints = result.get('hint_evaluation')
    mismatch = (hints['missing_names'] or hints['extra_names'] or
                any(row['status'] != 'in_expected' for row in hints['rows'])) if hints else (
                    result['missing'] or result['extra'] or result['uncertain'])
    raise SystemExit(int(bool(mismatch or result['preprocessor_present'] or result['issues'])))
