"""Compare base-list name candidates with a V2 Roslyn manifest."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from csharp_type_uses import type_uses


IMPLICIT_BASES = {'object', 'System.Object', 'System.ValueType', 'System.Enum', 'System.MulticastDelegate'}


def compare_bases(usage, manifest, target):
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
    return {'type': target, 'source_commit': manifest.get('SourceCommit'),
            'expected': sorted(expected), 'candidate_names': sorted(observed),
            'missing': sorted(expected - observed), 'extra': sorted(observed - expected),
            'uncertain': uncertain, 'preprocessor_present': target in usage.get('preprocessor_types', ()),
            'issues': usage['issues'], 'freshness_verified': False,
            'note': 'Name comparison only. Implicit framework bases are omitted. Binding is unverified.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('index', type=Path)
    parser.add_argument('type')
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    args = parser.parse_args()
    try:
        manifest = json.loads(args.index.read_text(encoding='utf-8-sig'))
        usage = type_uses(args.project, args.evaluated, args.root, include_types=True)
        result = compare_bases(usage, manifest, args.type)
    except (ImportError, OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Comparison failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    raise SystemExit(int(bool(result['missing'] or result['extra'] or result['uncertain'] or
                              result['preprocessor_present'] or result['issues'])))
