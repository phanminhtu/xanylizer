"""Single-build exact-position invocation/access gate grouping (opt-in diagnostics).

Run from the validated analyzer checkout; the two sibling instrumentation
modules patch only an in-memory _build_index. No runtime files are edited.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
import difflib
import hashlib
import inspect
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import time

import diagnose_invocation_gap_groups as invocation_diag
import diagnose_access_gap_groups as access_diag

OPERATIONS = {'invocation': 'Invocation', 'read': 'Read', 'write': 'Write', 'readwrite': 'ReadWrite',
              'syntaxinvocation': 'Invocation', 'syntaxread': 'Read',
              'syntaxwrite': 'Write', 'syntaxreadwrite': 'ReadWrite'}
MAX_STORED_EVENTS = 24
MAX_GROUP_EXAMPLES = 4


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], stderr=subprocess.PIPE,
                                   text=True, encoding='utf-8').strip()


def normalize_key(value):
    if isinstance(value, dict):
        file, line, col = value.get('file'), value.get('line'), value.get('column')
        operation = value.get('access', value.get('operation'))
    else:
        file, line, col, operation = value
    if not isinstance(file, str) or type(line) is not int or type(col) is not int or min(line,col) < 1:
        raise ValueError('Invalid missing reference position')
    path = PurePosixPath(file.replace('\\', '/'))
    if path.is_absolute() or '..' in path.parts or ':' in str(path) or not path.parts:
        raise ValueError('Missing reference path must be project-relative')
    kind = OPERATIONS.get(str(operation).lower())
    if not kind:
        raise ValueError('Unknown missing reference operation')
    return str(path).removeprefix('./'), line, col, kind


def load_missing(path):
    value = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    rows = value.get('rows')
    if not isinstance(rows, list):
        raise ValueError('Verified missing-members JSON with rows is required')
    targets = defaultdict(list)
    for row in rows:
        key = normalize_key(row)
        member = row.get('member')
        if not isinstance(member, str) or not member:
            raise ValueError('Missing row has no target symbol')
        # Do not collapse different expected symbols sharing one source anchor.
        if member in targets[key]:
            raise ValueError('Duplicate verified missing reference row')
        targets[key].append(member)
    actual = Counter(k[3] for k, values in targets.items() for _ in values)
    if (actual['Invocation'] != value.get('invocations') or
            sum(actual[k] for k in ('Read','Write','ReadWrite')) != value.get('accesses')):
        raise ValueError('Missing report counts disagree with exact reference rows')
    for name in ('analyzer', 'target'):
        if not re.fullmatch(r'[0-9a-fA-F]{40}', str(value.get(name, ''))):
            raise ValueError('Verified missing report must pin analyzer and target commits')
    return value, dict(targets)


def _original_line_map(original, augmented):
    """Translate access instrumenter's input line labels to original lines."""
    before, after = original.splitlines(), augmented.splitlines()
    result = {}
    for op, i, j, k, l in difflib.SequenceMatcher(None,before,after,autojunk=False).get_opcodes():
        if op == 'equal':
            for offset in range(j-i):
                result[k+offset+1] = i+offset+1
        elif op != 'insert':
            raise ValueError('Invocation instrumentation unexpectedly changed original source lines')
    if len(result) != len(before):
        raise ValueError('Original analyzer line mapping incomplete')
    return result


def _stage_rank(record):
    stage = record['stage']
    if stage.startswith(('invocation:selection:', 'invocation:extension:')):
        return 50
    if stage.startswith('access:deferred:'):
        return 50
    if stage.startswith('invocation:collector:'):
        return 30 if record.get('collected') or record.get('extension_route') else 25
    if stage.startswith('access:collector:'):
        if ':identifier:' in stage:
            return 15
        if ':member_access_expression:' in stage or ':member_binding_expression:' in stage:
            return 35
        if ':element_access_expression:' in stage or ':anonymous_object_creation_expression:' in stage:
            return 35
        return 5
    return 0


def _terminal_rank(record):
    stage = record['stage']
    # A deferred emitted edge at a missing position is useful evidence of
    # a possibly wrong target/anchor, never a successful expected binding.
    if stage.endswith(':emitted'):
        return 5
    if ':continue' in stage or stage.endswith(':break'):
        return 4
    if stage.endswith(':end'):
        return 3
    if ':collected:' in stage:
        return 2
    if ':set:' in stage:
        return 1
    return 0


def _stage_family(record):
    stage = record['stage']
    if stage.startswith('access:collector:'):
        return ':'.join(stage.split(':')[:3])
    if stage.startswith('access:deferred:'):
        return ':'.join(stage.split(':')[:3])
    return ':'.join(stage.split(':')[:2])


def _type_category(value):
    if value is None:
        return 'unknown'
    if isinstance(value, bool):
        return 'bool'
    if isinstance(value, (list, tuple)):
        # A nominal receiver tuple (owner,type) is not two arguments.
        if len(value) == 2 and isinstance(value[1], str) and value[1].startswith(
                ('global::','@global::','external::','@external::','#','!','~')):
            return _type_category(value[1])
        return 'tuple' if value else 'empty'
    if not isinstance(value, str):
        return type(value).__name__
    if value.startswith(('global::','@global::')):
        return 'source'
    if value.startswith(('external::','@external::')):
        return 'external'
    if value.startswith(('!','~','#~')):
        return 'generic'
    if value.endswith('[]'):
        return 'array'
    if value.endswith('[key]'):
        return 'dictionary-keyed'
    if value.startswith('#'):
        return 'scalar'
    if value in ('string','bool','char','byte','sbyte','short','ushort','int','uint','long','ulong',
                 'float','double','decimal','object','null','dynamic','boxed','generic'):
        return value
    return 'known'


def _argument_shape(record):
    args = record.get('arguments')
    if isinstance(args, (list,tuple)):
        return tuple(_type_category(arg) for arg in args[:8])
    if args is None and record.get('arguments_known') is False:
        return ('unproved',)
    return ('unknown',)


class PositionTrace:
    def __init__(self, expected_extension=None):
        self.expected_extension = expected_extension
        self.total = 0
        self.recent = deque(maxlen=MAX_STORED_EVENTS)
        self.best = None
        self.best_score = None
        self.evidence_by_family = {}
        self.collector_evidence = {}
        self.emitted = False

    def add(self, record):
        self.total += 1
        self.recent.append(record)
        family = _stage_family(record)
        rank = _stage_rank(record)
        # A normal source call may be considered by the fallback extension
        # loop too. Prefer the verified expected declaration family rather
        # than grouping ordinary overload failures under that fallback.
        if (self.expected_extension is True and record['stage'].startswith('invocation:extension:') or
                self.expected_extension is False and record['stage'].startswith('invocation:selection:')):
            rank += 10
        # Last meaningful non-null facts by family; reset when a new
        # matched parser/deferred candidate begins to avoid leaking stale values.
        if record['stage'].endswith((':start',':enter')):
            self.evidence_by_family[family] = {}
        evidence = self.evidence_by_family.setdefault(family,{})
        for key in ('syntax','receiver_kind','parent_kind','node_kind','reference_kind',
                    'context_known','target_known','arguments_known','scope_known',
                    'shadow_candidate','expression_role','route','current_route','target',
                    'arguments','argument_count','count','arity','candidate_count','targets_count',
                    'candidates_count','candidate_group_signatures_count','location','target_id',
                    'selected','enclosing','receiver_reference','lookup_mode','primitive',
                    'source_type','strict_collision','typed_nearest_exact','filtered_lookup',
                    'target_owner_known','receiver_owner_known','same_known','match_known',
                    'target_id_known','enclosing_known','readable','writable','external_instance',
                    'collected','extension_route'):
            if key in record:
                evidence[key] = record[key]
        if rank < 50 and rank >= self.collector_evidence.get('_rank',-1):
            self.collector_evidence = {**evidence, '_rank':rank}
            if family.startswith('access:collector:') and len(family.split(':')) == 3:
                self.collector_evidence['collector_node_kind'] = family.rsplit(':',1)[1]
        if record['stage'].endswith(':emitted'):
            self.emitted = True
        score = (rank,_terminal_rank(record),self.total)
        if self.best_score is None or score >= self.best_score:
            self.best_score = score
            self.best = dict(record)
            self.best_evidence = dict(evidence)

    def summary(self):
        if self.best is None:
            return {'stage':'unseen','analyzer_line':None,'event_count':0,'expected_extension':self.expected_extension,'evidence':{}}
        best = self.best
        collector = {k:v for k,v in self.collector_evidence.items() if k != '_rank'}
        evidence = {**collector, **self.best_evidence}
        # Exact per-event gate facts override earlier collection evidence.
        for k in list(evidence):
            if k in best:
                evidence[k] = best[k]
        return {'stage':best['stage'],'analyzer_line':best.get('analyzer_line'),
                'expected_extension':self.expected_extension,'event_count':self.total,'retained_event_count':len(self.recent),
                'emitted_at_position':self.emitted,'evidence':evidence}


def _group_key(key, summary):
    op = key[3]
    ev = summary['evidence']
    stage = summary['stage']
    if summary.get('emitted_at_position'):
        stage = 'emitted-at-missing-anchor'
    # Group by proof barrier, AST/receiver shape and known/unknown type
    # evidence, not individual member spelling or complete source type names.
    arity = ev.get('argument_count', ev.get('count'))
    if type(arity) is not int:
        arity = None
    receiver_type = ev.get('reference_kind') or _type_category(ev.get('receiver_reference') or
                    ev.get('source_type') or ev.get('route'))
    return (op, stage, summary.get('analyzer_line'), summary.get('expected_extension'),
            ev.get('syntax') or ev.get('collector_node_kind') or ev.get('node_kind'),
            ev.get('receiver_kind'),receiver_type,arity,_argument_shape(ev),
            ev.get('context_known'),ev.get('target_known'),ev.get('arguments_known'),
            ev.get('scope_known'),ev.get('shadow_candidate'),ev.get('target_id_known'),
            ev.get('candidates_count') if type(ev.get('candidates_count')) is int else ev.get('candidate_count'))


def grouped_report(targets, traces, include_events=False):
    groups = {}
    positions = []
    for key in sorted(targets):
        summary = traces[key].summary()
        gkey = _group_key(key,summary)
        if gkey not in groups:
            fields = ('operation','stage','analyzer_line','expected_extension','syntax','receiver_kind','receiver_type',
                      'argument_count','argument_shape','context_known','target_known','arguments_known',
                      'scope_known','shadow_candidate','target_id_known','candidate_count')
            groups[gkey] = {**dict(zip(fields,gkey)), 'position_count':0, 'missing_reference_count':0,
                            'examples':[]}
        group = groups[gkey]
        group['position_count'] += 1
        group['missing_reference_count'] += len(targets[key])
        row = {'file':key[0],'line':key[1],'column':key[2],'operation':key[3],
               'members':targets[key], **summary}
        if include_events:
            row['events'] = list(traces[key].recent)
        positions.append(row)
        if len(group['examples']) < MAX_GROUP_EXAMPLES:
            group['examples'].append({k:row[k] for k in ('file','line','column','members','evidence')})
    ranked = sorted(groups.values(),key=lambda x:(-x['missing_reference_count'],x['operation'],
                     x['stage'],x['analyzer_line'] or 0))
    for i, group in enumerate(ranked,1):
        group['group_id'] = i
    return ranked, positions


def install_combined(module, targets, expected_extensions=None):
    """Instrument one original _build_index in memory; return traces and restore."""
    original = module._build_index
    lines, first = inspect.getsourcelines(original)
    base_source = ''.join(lines)
    invocation_keys = [key for key in targets if key[3]=='Invocation']
    access_keys = [key for key in targets if key[3]!='Invocation']
    inv_source = invocation_diag.instrument(base_source,invocation_keys) if invocation_keys else base_source
    line_map = _original_line_map(base_source,inv_source)
    combined = access_diag.instrument(inv_source,access_keys) if access_keys else inv_source
    traces = {key:PositionTrace((expected_extensions or {}).get(key)) for key in targets}
    metrics = {'normalizer_errors':Counter(),'unrequested_events':0,'unmapped_events':0}
    events = 0

    def callback(stage, lineno, local_values):
        nonlocal events
        try:
            if stage.startswith('invocation:'):
                record = invocation_diag.event(stage,lineno,local_values)
                keys = [(record['file'],record['line'],record['column'],'Invocation')] if record else []
                absolute = lineno+first-1
            elif stage.startswith('access:'):
                record = access_diag.event(stage,lineno,local_values)
                keys = [tuple(k) for k in record.get('keys',())] if record else []
                original_line = line_map.get(lineno)
                absolute = original_line+first-1 if original_line is not None else None
            else:
                return
            if not record:
                return
            if absolute is None:
                metrics['unmapped_events'] += 1
                return
            # Normalizers emit bounded structured data. No raw local object
            # is retained, even if multiple target symbols share the anchor.
            record = {k:v for k,v in record.items() if k not in ('keys','file','line','column','gate','analyzer_line')}
            record['analyzer_line'] = absolute
            json.dumps(record)  # Fail closed for any unexpected non-JSON value.
            for raw_key in keys:
                key = normalize_key(raw_key)
                if key not in traces:
                    metrics['unrequested_events'] += 1
                    continue
                traces[key].add(record)
                events += 1
        except (ValueError,TypeError,KeyError,AttributeError,IndexError) as error:
            # Diagnostics must not alter normal analyzer semantics; reject
            # this diagnostic report on completion if any callback failed.
            metrics['normalizer_errors'][type(error).__name__] += 1

    before = {k:v for k,v in module.__dict__.items() if k.startswith('_gap_')}
    module.__dict__['_gap_event'] = callback
    def restore():
        module._build_index = original
        for key in list(module.__dict__):
            if key.startswith('_gap_') and key not in before:
                del module.__dict__[key]
        module.__dict__.update(before)
    try:
        exec(compile(combined,module.__file__,'exec'),module.__dict__)
    except Exception:
        restore()
        raise
    def counts():
        return {**metrics,'normalizer_errors':dict(metrics['normalizer_errors']),'events':events}
    return traces,counts,restore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',required=True,type=Path)
    parser.add_argument('--evaluated',required=True,type=Path)
    parser.add_argument('--missing-report',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--expected-manifest-sha256',help='Compare to independently verified normal index, when available')
    parser.add_argument('--expected-report-analyzer',help='Exact baseline analyzer SHA in the missing report')
    parser.add_argument('--expected-analyzer',help='Exact candidate analyzer SHA to execute; defaults to report analyzer')
    parser.add_argument('--analyzer-root',type=Path,default=Path.cwd())
    parser.add_argument('--replace',action='store_true')
    parser.add_argument('--include-events',action='store_true')
    args = parser.parse_args()
    if args.expected_manifest_sha256 and not re.fullmatch(r'[0-9a-fA-F]{64}',args.expected_manifest_sha256):
        raise SystemExit('Invalid expected verified manifest SHA256.')
    report,targets = load_missing(args.missing_report)
    analyzer_root=args.analyzer_root.resolve()
    project=args.project.resolve()
    analyzer=git(analyzer_root,'rev-parse','HEAD')
    source=git(project.parent,'rev-parse','HEAD')
    expected_report_analyzer = args.expected_report_analyzer or report['analyzer']
    expected_analyzer = args.expected_analyzer or report['analyzer']
    if (not re.fullmatch(r'[0-9a-fA-F]{40}',expected_report_analyzer) or
            not re.fullmatch(r'[0-9a-fA-F]{40}',expected_analyzer) or
            report['analyzer'].lower()!=expected_report_analyzer.lower() or
            analyzer.lower()!=expected_analyzer.lower() or source.lower()!=report['target'].lower()):
        raise SystemExit('Pinned report analyzer/candidate analyzer/source commits differ.')

    sys.path.insert(0,str(analyzer_root))
    import csharp_syntax_index as indexer
    result = {'format':'binding-gap-groups-v1','analyzer':analyzer,'source':source,
              'analyzer_tree':git(analyzer_root,'rev-parse','HEAD^{tree}'),
              'verification_commit':report.get('verification_commit'),
              'report_analyzer':report['analyzer'],'expected_report_analyzer':expected_report_analyzer,
              'expected_analyzer':expected_analyzer,
              'missing_report_sha256':digest(args.missing_report),
              'evaluated_sha256':digest(args.evaluated),
              'analyzer_source_sha256':digest(Path(indexer.__file__)),
              'expected_manifest_sha256':args.expected_manifest_sha256.lower() if args.expected_manifest_sha256 else None,
              'instrumentation_sha256':{ 'invocation':digest(invocation_diag.__file__),
                                        'access':digest(access_diag.__file__)},
              'missing_reference_count':sum(map(len,targets.values())),
              'missing_position_count':len(targets)}
    expected_kinds = defaultdict(set)
    for row in report['rows']:
        key = normalize_key(row)
        if key[3] == 'Invocation' and type(row.get('extension')) is bool:
            expected_kinds[key].add(row['extension'])
    expected_extensions = {key:next(iter(kinds)) for key,kinds in expected_kinds.items() if len(kinds)==1}
    traces,counts,restore=install_combined(indexer,targets,expected_extensions)
    t=time.monotonic()
    try:
        manifest=indexer.build_index(project,args.evaluated.resolve(),replace=args.replace)
        result['manifest_sha256']=digest(manifest)
        result['manifest_equal']=(result['manifest_sha256']==result['expected_manifest_sha256']
                                  if result['expected_manifest_sha256'] else None)
    finally:
        restore()
        result['seconds']=round(time.monotonic()-t,3)
        result['diagnostic_metrics']=counts()
        groups,positions=grouped_report(targets,traces,args.include_events)
        result['groups']=groups
        result['positions']=positions
        result['group_count']=len(groups)
        result['seen_position_count']=sum(trace.total>0 for trace in traces.values())
        result['unseen_position_count']=len(traces)-result['seen_position_count']
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if (result.get('manifest_equal') is False or result['diagnostic_metrics']['normalizer_errors'] or
            result['diagnostic_metrics']['unrequested_events'] or result['diagnostic_metrics']['unmapped_events']):
        raise SystemExit('Diagnostic manifest parity or event normalization failed; do not trust grouping.')
    print(json.dumps({k:result[k] for k in ('manifest_equal','missing_reference_count',
               'missing_position_count','seen_position_count','unseen_position_count','group_count','seconds')}))


if __name__=='__main__':
    main()
