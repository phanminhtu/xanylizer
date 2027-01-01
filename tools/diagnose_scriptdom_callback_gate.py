"""Opt-in exact-position contextual IEnumerable callback diagnostics.

Piggybacks the normal pinned diagnose_binding_gap_groups build. Deep tracing
activates only for one nominated source token, preserves normal analyzer
behavior, and records bounded type/proof data rather than source text.
"""
from __future__ import annotations

import argparse
import functools
import json
from pathlib import Path
import sys

DEFAULT_FILE = 'src/Presentation/WinForms/BaseForm/DialogSys/SqlScriptRefactorHelper.cs'
DEFAULT_LINE = 414
DEFAULT_COLUMN = 37
MAX_EVENTS = 128
HELPERS = frozenset({
    'enumerable_action_call','external_interface_sequence_element','external_expression_reference',
    'declared_nominal_collection_reference','lambda_action_shape','pattern_only_action_parameter',
    'element_method_requires_element','nominal_callback_argument_requires_element',
    'no_extension_alternative','cli_extension_absent','receiver','receiver_reference',
    'exact_closed_nominal_slot','implicit_conversion','external_extension_safe','local_names',
})
DIRECT_ONLY = frozenset({'receiver','receiver_reference','implicit_conversion','local_names',
    'external_expression_reference','external_extension_safe','exact_closed_nominal_slot'})


def pos(raw,node,codec):
    if node is None or raw is None:
        return None
    from csharp_syntax import source_position
    at=source_position(raw,node,codec,'')
    return [at['line'],at['column']]


def install(trace_file,trace_line,trace_column):
    from csharp_extension_binding import ExtensionBindings
    original=ExtensionBindings.enumerable_action_call
    events=[]
    active_scopes=frozenset()
    stats={'matched_entry_count':0,'dropped_event_count':0,'error_count':0}
    def emit(record):
        if len(events)>=MAX_EVENTS:
            stats['dropped_event_count']+=1
            return
        events.append(record)

    def nominal(value):
        # Only structural type identities from internal binding APIs.
        if value is None or isinstance(value,bool):
            return value
        if isinstance(value,str):
            if len(value)<=360 and all(c.isalnum() or c in '.:_<>+`#@!,$?[]~' for c in value):
                return value
            return '<opaque>'
        if isinstance(value,(tuple,list)) and len(value)<=3:
            return [nominal(x) for x in value]
        return '<opaque>'

    def summarize(frame,result,lines):
        loc=frame.f_locals
        fn=frame.f_code.co_name
        record={'helper':fn,'analyzer_file':Path(frame.f_code.co_filename).name,
                'return_line':frame.f_lineno,'visited_lines':sorted(lines)}
        if fn=='local_names':
            record['result_known']=result is not None
            record['name_count']=len(result) if isinstance(result,(set,frozenset)) else None
        elif fn=='lambda_action_shape' and isinstance(result,tuple):
            record['result']=[result[0],nominal(result[1]),result[2]]
        elif isinstance(result,(str,bool)) or result is None or fn in (
                'external_expression_reference','declared_nominal_collection_reference',
                'receiver_reference','receiver'):
            record['result']=nominal(result)
        else:
            record['result_known']=result is not None
        raw,codec,node=loc.get('raw'),loc.get('codec'),loc.get('node')
        if node is not None and raw is not None and codec is not None:
            record['node_kind']=node.type
            record['position']=pos(raw,node,codec)
        for key in ('reference','actual','element','element_value','interface_slot','hashset_slot','slot',
                    'formal','source','target','current','name','spelling','pattern_only','found'):
            if key in loc:
                record[key]=nominal(loc[key])
        for key in ('rows','candidates','possible_namespaces','exact','visited','seen'):
            value=loc.get(key)
            if isinstance(value,(list,tuple,set,frozenset,dict)):
                record[key+'_count']=len(value)
        if fn=='nominal_callback_argument_requires_element':
            group=loc.get('group')
            record['formal_group_return']=nominal(group[0]) if group else None
            record['formal_group_count']=len(group[1]) if group else None
            if group and len(group[1])<=4:
                record['formal_group']=nominal(group[1])
            locals_=loc.get('locals_')
            record['lambda_locals_known']=locals_ is not None
            if locals_ is not None:
                record['lambda_parameter_shadowed']=loc.get('parameter') in locals_
        if fn in ('no_extension_alternative','cli_extension_absent'):
            bindings=loc.get('bindings')
            name=loc.get('name')
            if bindings is not None and isinstance(name,str):
                obj=bindings.external_types.get('System.Object')
                global_names=obj[22] if obj and len(obj)>22 else None
                owners=obj[26] if obj and len(obj)>26 else None
                record['cli_inventory_complete']=isinstance(global_names,(set,frozenset,list,tuple))
                record['cli_name_present']=name in global_names if record['cli_inventory_complete'] else None
                record['source_extension_inventory_complete']=bool(bindings.source_extension_inventory_complete)
                record['source_extension_name_present']=name in bindings.source_extension_names
                origins=owners.get(name) if isinstance(owners,dict) else None
                record['cli_scope_inventory_complete']=isinstance(owners,dict)
                record['cli_name_origins']=list(origins[:12]) if isinstance(origins,(tuple,list)) else None
                record['cli_visible_conflicts']=sorted(set(origins)&active_scopes)[:12] if isinstance(origins,(tuple,list)) else None
                record['lexical_namespace_count']=len(active_scopes)
        return record

    def trace(frame,event,arg):
        fn=frame.f_code.co_name
        if event!='call' or fn not in HELPERS or Path(frame.f_code.co_filename).name not in (
                'csharp_extension_binding.py','csharp_receiver_binding.py'):
            return None
        caller=frame.f_back.f_code.co_name if frame.f_back else ''
        if fn in DIRECT_ONLY and caller not in (
                'enumerable_action_call','nominal_callback_argument_requires_element','pattern_only_action_parameter',
                'element_method_requires_element','external_interface_sequence_element'):
            return None
        if fn in ('element_method_requires_element','nominal_callback_argument_requires_element'):
            node=frame.f_locals.get('node')
            if node is None or node.type!='invocation_expression':
                return None
        lines=set()
        def local_trace(frame,event,arg):
            if event=='line':
                lines.add(frame.f_lineno)
            elif event=='return':
                try:
                    emit(summarize(frame,arg,lines))
                except Exception:
                    stats['error_count']+=1
            return local_trace
        return local_trace

    @functools.wraps(original)
    def wrapped(self,invocation,method,owner,raw,codec,bindings,aliases,namespaces):
        nonlocal active_scopes
        args=self,invocation,method,owner,raw,codec,bindings,aliases,namespaces
        caller=sys._getframe(1)
        file=str(caller.f_locals.get('file','')).replace('\\','/').removeprefix('./')
        if file!=trace_file:
            return original(*args)
        fn=invocation.child_by_field_name('function')
        member=fn.child_by_field_name('name') if fn and fn.type=='member_access_expression' else None
        if member is None or pos(raw,member,codec)!=[trace_line,trace_column]:
            return original(*args)
        stats['matched_entry_count']+=1
        previous=sys.gettrace()
        if previous is not None:
            stats['error_count']+=1
            return original(*args)
        try:
            active_scopes=frozenset(namespaces or ())
            sys.settrace(trace)
            return original(*args)
        finally:
            sys.settrace(previous)
            active_scopes=frozenset()

    ExtensionBindings.enumerable_action_call=wrapped
    def restore():
        ExtensionBindings.enumerable_action_call=original
    def report():
        return {'format':'exact-contextual-callback-gates-v1','position':[trace_file,trace_line,trace_column],
                **stats,'event_count':len(events),'events':events}
    return report,restore


def main():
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
    reporter,restore=install(opts.trace_file,opts.trace_line,opts.trace_column)
    try:
        diag.main()
    finally:
        restore()
        result=reporter()
        opts.trace_output.parent.mkdir(parents=True,exist_ok=True)
        opts.trace_output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
        if result['error_count'] or result['dropped_event_count'] or result['matched_entry_count']!=1:
            raise SystemExit('Exact supplemental diagnostic incomplete; see trace output.')


if __name__=='__main__':
    main()
