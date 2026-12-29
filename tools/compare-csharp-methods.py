"""Check whether same-type method candidates contain the indexed Roslyn target."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from csharp_method_candidates import method_candidates
from query_index import Index


def compare_methods(candidates, index, owner, limit=20, include_inherited=False, scalar_hints=False,
                    hints_only=False):
    if limit < 0:
        raise ValueError('Limit must be non-negative.')
    counts, hints, scalars, examples = Counter(), Counter(), Counter(), []
    for call in candidates['calls']:
        if owner is not None and call['owner'] != owner:
            continue
        if hints_only and not call.get('scalar_hint'):
            continue
        call_owner = call['owner']
        pos = call['position']
        declarations = set()
        refs = [row for row in index.at(call_owner, pos['file'], pos['line'], pos['column'], limit=0)['items']
                if row['relation'] == 'reference' and row['kind'] == 'Invocation' and
                row['symbol'] and row['symbol']['kind'] == 'Method']
        if not refs:
            status = 'no_indexed_invocation'
        elif len({(r['symbol']['type'], r['symbol']['name']) for r in refs}) != 1:
            status = 'multiple_indexed_targets'
        elif include_inherited and refs[0]['symbol']['type'] != call_owner:
            symbol = refs[0]['symbol']
            matches = index.query('symbol', symbol['name'], limit=0)
            declarations = {tuple(p) for match in matches if match['symbol'] == symbol['name']
                            and match['id'].startswith(symbol['type'] + '#') for p in match['declarations']}
            positions = {(m['position']['file'], m['position']['line'], m['position']['column'])
                         for m in call['candidates']}
            status = ('selected_in_candidates' if declarations & positions else
                      'selected_missing' if declarations else 'outside_owner')
        elif refs[0]['symbol']['type'] != call_owner or not refs[0]['symbol']['id']:
            status = 'outside_owner'
        else:
            symbols = index.query('symbol', refs[0]['symbol']['id'], limit=0)
            declarations = {tuple(p) for symbol in symbols for p in symbol['declarations']}
            positions = {(m['position']['file'], m['position']['line'], m['position']['column'])
                         for m in call['candidates']}
            status = ('selected_in_candidates' if declarations & positions else
                      'selected_missing' if declarations else 'missing_declaration')
        counts[status] += 1
        hint = call.get('identity_hint')
        if hint:
            location = (hint['file'], hint['line'], hint['column'])
            hints['matched' if location in declarations else 'mismatched' if declarations else 'unverified'] += 1
        scalar = call.get('scalar_hint')
        scalar_status = None
        if scalar_hints and scalar:
            location = (scalar['file'], scalar['line'], scalar['column'])
            scalar_status = 'matched' if location in declarations else 'mismatched' if declarations else 'unverified'
            scalars[scalar_status] += 1
        if (status != 'selected_in_candidates' or scalar_status in ('mismatched', 'unverified')) and (not limit or len(examples) < limit):
            examples.append({'owner': call_owner, 'position': pos, 'name': call['name'],
                             'status': status, 'scalar_status': scalar_status})
    result = {'type': owner, 'counts': dict(counts), 'identity_hints': dict(hints), 'examples': examples, 'issues': candidates['issues'],
            'freshness_verified': False,
            'note': 'Candidate recall only. This does not select an overload or verify binding.'}
    if scalar_hints:
        result['scalar_hints'] = dict(scalars)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('index', type=Path)
    parser.add_argument('owner', nargs='?', help='Exact type name, or omit with --all-scalar-hints')
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--include-inherited', action='store_true', help='Compare source base methods using this index')
    parser.add_argument('--scalar-hints', action='store_true', help='Compare restricted scalar overload hints')
    parser.add_argument('--all-scalar-hints', action='store_true', help='Compare only hinted calls across all types')
    parser.add_argument('--limit', type=int, default=20)
    args = parser.parse_args()
    if (args.owner is None) != args.all_scalar_hints:
        parser.error('Provide an owner or --all-scalar-hints.')
    try:
        scalar = args.scalar_hints or args.all_scalar_hints
        inherited = args.include_inherited or scalar
        result = compare_methods(method_candidates(args.project, args.evaluated, args.root,
                                                   index=args.index if inherited else None,
                                                   scalar_hints=scalar),
                                 Index(args.index), args.owner, args.limit, inherited, scalar, args.all_scalar_hints)
    except (ImportError, OSError, ValueError, KeyError, IndexError) as error:
        parser.exit(1, 'Comparison failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    counts = result['counts']
    raise SystemExit(int(bool(result['issues'] or result['identity_hints'].get('mismatched') or
                              result.get('scalar_hints', {}).get('mismatched') or
                              (args.all_scalar_hints and result.get('scalar_hints', {}).get('unverified')) or not counts or
                              any(key != 'selected_in_candidates' for key in counts))))
