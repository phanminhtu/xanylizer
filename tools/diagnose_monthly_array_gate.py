"""Opt-in exact-position supplemental array-consumer diagnostics.

Run alongside tools/diagnose_binding_gap_groups.py on an isolated verified
checkout. The normal gap tool, report pins and manifest parity gate remain
unchanged. Only a targeted call executes under sys.settrace; no source text,
AST objects, complete metadata inventories or unrelated positions are recorded.
"""
from __future__ import annotations

import argparse
import ast
import functools
import json
from pathlib import Path
import sys

DEFAULT_FILE = 'src/Presentation/WinForms/BaseForm/FrmBaseToolbarMonthlySale.cs'
DEFAULT_LINE = 647
DEFAULT_COLUMN = 114
MAX_EVENTS = 128

HELPERS = frozenset({
    'deferred_source_array_consumer', 'result_array_scope_safe',
    'cli_extension_absent', 'lambda_action_shape', 'array_lambda_indexer',
    'array_lambda_key_requires_element', 'captured_index_type',
    'array_action_object_key_or_unused', 'resolve_array',
    'resolve_exact_array_zero', 'external_indexer', 'unshadowed_qualifier',
    'external_extension_safe',
})


def pos(raw, node, codec):
    if node is None or raw is None:
        return None
    from csharp_syntax import source_position
    at = source_position(raw, node, codec, '')
    return [at['line'], at['column']]


def install(indexer, trace_file, trace_line, trace_column):
    import csharp_extension_binding as ext
    module = ext.ExtensionBindings
    original = module.deferred_source_array_consumer
    existing_handoff = indexer.__dict__.get('_monthly_array_handoff')
    wanted = trace_file, trace_line, trace_column
    events = []
    stats = {'matched_entry_count': 0, 'dropped_event_count': 0, 'error_count': 0}
    def emit(event):
        if len(events) >= MAX_EVENTS:
            stats['dropped_event_count'] += 1
            return
        events.append(event)

    def summarize(frame, result, lines):
        loc = frame.f_locals
        fn = frame.f_code.co_name
        event = {'helper': fn, 'analyzer_file': Path(frame.f_code.co_filename).name,
                 'return_line': frame.f_lineno, 'visited_lines': sorted(lines)}
        if result is None or type(result) in (bool, int, str):
            # Result strings from these allow-listed helpers are inferred
            # type identities, not raw source tokens or text.
            event['result'] = result
        elif fn == 'lambda_action_shape' and isinstance(result, tuple):
            event['result'] = list(result)
        else:
            event['result_known'] = True
        raw, codec, node = loc.get('raw'), loc.get('codec'), loc.get('node')
        if node is not None and raw is not None and codec is not None:
            event['node_kind'] = node.type
            event['position'] = pos(raw, node, codec)
        for key in ('count','producer_count','non_generic_safe','element','element_value',
                    'key_type','kind','name','producer_name'):
            value = loc.get(key)
            if type(value) in (int, bool, str) or key in loc and value is None:
                event[key] = value
        # These fields contain only the nominated call's candidate set.
        for key in ('rows','possible','elements','exact','signatures'):
            value = loc.get(key)
            if isinstance(value,(tuple,list,set,frozenset,dict)):
                event[key+'_count'] = len(value)
        if fn == 'deferred_source_array_consumer':
            possible, self = loc.get('possible'), loc.get('self')
            if possible is not None and self is not None:
                event['candidate_array_return_types'] = [
                    self.array_returns.get(row[1]) for row in possible[:12]]
                event['candidate_array_return_count'] = sum(
                    row[1] in self.array_returns for row in possible)
            event['shape'] = list(loc['shape']) if isinstance(loc.get('shape'),tuple) else None
            event['selected_location_known'] = bool(loc.get('location'))
        if fn in ('result_array_scope_safe','cli_extension_absent'):
            bindings, namespaces = loc.get('bindings'), loc.get('namespaces')
            name = loc.get('name')
            if bindings is not None and isinstance(name,str):
                obj = bindings.external_types.get('System.Object')
                global_names = obj[22] if obj and len(obj)>22 else None
                owners = obj[26] if obj and len(obj)>26 else None
                event['cli_inventory_complete'] = isinstance(global_names,(set,frozenset,list,tuple))
                event['cli_name_present'] = name in global_names if event['cli_inventory_complete'] else None
                event['cli_scope_inventory_complete'] = isinstance(owners,dict)
                origins = owners.get(name) if isinstance(owners,dict) else None
                event['cli_name_origins'] = list(origins[:12]) if isinstance(origins,(tuple,list)) else None
                event['cli_visible_conflicts'] = sorted(set(origins)&set(namespaces))[:12] if (
                    isinstance(origins,(tuple,list)) and isinstance(namespaces,(set,frozenset))) else None
                event['lexical_namespace_count'] = len(namespaces) if namespaces else 0
                event['source_extension_inventory_complete'] = bool(bindings.source_extension_inventory_complete)
                extensions = bindings.extension_bindings
                event['static_import'] = bool(extensions and extensions.static_import)
                event['global_scope_complete'] = bool(extensions and extensions.global_scope_complete)
        return event

    def trace(frame, event, arg):
        fn = frame.f_code.co_name
        if event != 'call' or fn not in HELPERS or Path(frame.f_code.co_filename).name not in (
                'csharp_extension_binding.py','csharp_receiver_binding.py'):
            return None
        if fn.startswith('array_lambda_'):
            node = frame.f_locals.get('node')
            if node is None or node.type != 'element_access_expression':
                return None
        lines = set()
        def local_trace(frame,event,arg):
            if event == 'line':
                lines.add(frame.f_lineno)
            elif event == 'return':
                try:
                    emit(summarize(frame,arg,lines))
                except Exception:
                    stats['error_count'] += 1
            return local_trace
        return local_trace

    @functools.wraps(original)
    def wrapped(self,node,receiver,method,owner,raw,codec,bindings,aliases,namespaces):
        # File identity is taken from the already-running collector; no
        # filesystem path is looked up or source text emitted. Only the
        # required UTF-16 token location activates deep tracing.
        args = self,node,receiver,method,owner,raw,codec,bindings,aliases,namespaces
        caller = sys._getframe(1)
        file = str(caller.f_locals.get('file','')).replace('\\','/').removeprefix('./')
        if file != trace_file:
            return original(*args)
        fn = node.child_by_field_name('function')
        member = fn.child_by_field_name('name') if fn and fn.type=='member_access_expression' else None
        if member is None or pos(raw,member,codec) != [trace_line,trace_column]:
            return original(*args)
        stats['matched_entry_count'] += 1
        # Do not override another active trace. Normal gap instrumentation is
        # AST-based and does not use sys.settrace.
        previous = sys.gettrace()
        if previous is not None:
            stats['error_count'] += 1
            return original(*args)
        try:
            sys.settrace(trace)
            return original(*args)
        finally:
            sys.settrace(previous)

    def handoff(stage, relative_line, local_values):
        try:
            outer = local_values.get('outer_site')
            if not outer or tuple(outer[1:]) != wanted:
                return
            bound = local_values.get('bound_results',{})
            producer_site = local_values.get('producer_site')
            selected = bound.get(producer_site,())
            item = {'helper':'deferred_array_handoff','stage':stage,'augmented_relative_line':relative_line,
                    'producer_position':list(producer_site[2:]) if producer_site else None,
                    'producer_selected_count':len(selected),'outer_selected_count':len(bound.get(outer,())),
                    'allowed_producer_count':len(local_values.get('allowed',())),
                    'expected_element':local_values.get('element')}
            if len(selected)==1:
                producer_owner, producer_id = next(iter(selected))
                row = local_values['rows_by_owner'][producer_owner][producer_id]
                location = producer_owner,*row[2:5]
                item['producer_kind']=row[1]
                item['producer_allowed']=location in local_values['allowed']
                item['producer_array_return']=local_values['extensions'].array_returns.get(location)
            emit(item)
        except Exception:
            stats['error_count'] += 1

    module.deferred_source_array_consumer = wrapped
    indexer.__dict__['_monthly_array_handoff'] = handoff
    def restore():
        module.deferred_source_array_consumer = original
        if existing_handoff is None:
            indexer.__dict__.pop('_monthly_array_handoff',None)
        else:
            indexer.__dict__['_monthly_array_handoff']=existing_handoff
    def report():
        return {'format':'exact-array-consumer-gates-v1','position':list(wanted),
                **stats,'event_count':len(events),'events':events}
    return report,restore


def augment_handoff(source, trace_file, trace_line, trace_column):
    """Insert bounded callbacks only into the single deferred array loop."""
    tree=ast.parse(source)
    loops=[n for n in ast.walk(tree) if isinstance(n,ast.For) and isinstance(n.iter,ast.Name)
           and n.iter.id=='deferred_array_consumers']
    if len(loops)!=1:
        raise ValueError('Unknown deferred array loop')
    loop=loops[0]
    lines=source.splitlines(keepends=True)
    inserts=[]
    def add(stmt,stage):
        inserts.append((stmt.lineno-1,' '*stmt.col_offset+
            f'if outer_site[1:] == {(trace_file,trace_line,trace_column)!r}: _monthly_array_handoff({stage!r}, {stmt.lineno}, locals())\n'))
    add(loop.body[0],'enter')
    for child in ast.walk(loop):
        if isinstance(child,ast.Continue):
            add(child,'continue')
        elif isinstance(child,ast.Expr) and isinstance(child.value,ast.Call) and isinstance(child.value.func,ast.Attribute) and (
                isinstance(child.value.func.value,ast.Name) and child.value.func.value.id=='edges' and child.value.func.attr=='append'):
            add(child,'emit')
    for i,line in sorted(inserts,reverse=True):
        lines.insert(i,line)
    return ''.join(lines)


def main():
    # Parse only supplemental switches; pass all ordinary arguments unchanged.
    parser=argparse.ArgumentParser(add_help=False)
    parser.add_argument('--trace-output',required=True,type=Path)
    parser.add_argument('--trace-file',default=DEFAULT_FILE)
    parser.add_argument('--trace-line',default=DEFAULT_LINE,type=int)
    parser.add_argument('--trace-column',default=DEFAULT_COLUMN,type=int)
    opts,remaining=parser.parse_known_args()
    sys.argv=[sys.argv[0]]+remaining
    analyzer_parser=argparse.ArgumentParser(add_help=False)
    analyzer_parser.add_argument('--analyzer-root',type=Path,default=Path.cwd())
    a,_=analyzer_parser.parse_known_args(remaining)
    root=a.analyzer_root.resolve()
    sys.path[:0]=[str(root/'tools'),str(root)]
    import diagnose_binding_gap_groups as diag
    import csharp_syntax_index as indexer
    reporter,restore=install(indexer,opts.trace_file,opts.trace_line,opts.trace_column)
    old_instrument=diag.invocation_diag.instrument
    def instrument(source,missing_keys):
        normal=old_instrument(source,missing_keys)
        return augment_handoff(normal,opts.trace_file,opts.trace_line,opts.trace_column)
    diag.invocation_diag.instrument=instrument
    try:
        diag.main()
    finally:
        diag.invocation_diag.instrument=old_instrument
        restore()
        result=reporter()
        opts.trace_output.parent.mkdir(parents=True,exist_ok=True)
        opts.trace_output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
        if result['error_count'] or result['dropped_event_count'] or result['matched_entry_count'] != 1:
            raise SystemExit('Exact supplemental diagnostic incomplete; see trace output.')


if __name__=='__main__':
    main()
