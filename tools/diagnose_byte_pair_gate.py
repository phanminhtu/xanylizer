"""Opt-in exact-position byte-vector pair extension diagnostics.

Piggybacks the normal pinned gap diagnostic. Only the nominated call executes
under deep tracing; normal index semantics and manifest parity are unchanged.
"""
from __future__ import annotations

import argparse
import functools
import json
from pathlib import Path
import sys

DEFAULT_FILE='src/Presentation/WinForms/MyControl/BaseControl/ExtentionMethod/ControlExtetion.cs'
DEFAULT_LINE=730
DEFAULT_COLUMN=38
MAX_EVENTS=128
HELPERS=frozenset({'exact_external_byte_pair_call','impossible_external_array_conversion',
    'result_array_scope_safe','exact_external_byte_producer','external_array_invocation',
    'cli_extension_absent','select_overload','external_extension_safe','receiver','receiver_reference',
    'external_expression_reference','scalar_arguments'})


def pos(raw,node,codec):
    if node is None or raw is None:
        return None
    from csharp_syntax import source_position
    at=source_position(raw,node,codec,'')
    return [at['line'],at['column']]


def nominal(value):
    if value is None or type(value) in (bool,int):
        return value
    if isinstance(value,str):
        if len(value)<=360 and all(c.isalnum() or c in '.:_<>+`#@!,$?[]~' for c in value):
            return value
        return '<opaque>'
    if isinstance(value,(tuple,list)) and len(value)<=8:
        return [nominal(x) for x in value]
    return '<opaque>'


def install(trace_file,trace_line,trace_column):
    from csharp_extension_binding import ExtensionBindings
    original=ExtensionBindings.exact_external_byte_pair_call
    events=[]
    active_scopes=frozenset()
    stats={'matched_entry_count':0,'dropped_event_count':0,'error_count':0}
    def emit(record):
        if len(events)>=MAX_EVENTS:
            stats['dropped_event_count']+=1
            return
        events.append(record)

    def summarize(frame,result,lines):
        loc=frame.f_locals
        fn=frame.f_code.co_name
        record={'helper':fn,'analyzer_file':Path(frame.f_code.co_filename).name,
                'return_line':frame.f_lineno,'visited_lines':sorted(lines)}
        if fn=='exact_external_byte_pair_call':
            record['result_known']=result is not None
        else:
            record['result']=nominal(result)
        raw,codec,node=loc.get('raw'),loc.get('codec'),loc.get('node')
        if node is not None and raw is not None and codec is not None:
            record['node_kind']=node.type
            record['position']=pos(raw,node,codec)
        for key in ('reference','source','target','expected','name','spelling','selected','current','element',
                    'arguments','values','receiver_reference'):
            if key in loc:
                # AST nodes and raw expression content are not serialized.
                if isinstance(loc[key],(str,bool,int,tuple,list)) or loc[key] is None:
                    record[key]=nominal(loc[key])
        for key in ('candidates','rows','signatures','seen','targets'):
            value=loc.get(key)
            if isinstance(value,(list,tuple,set,frozenset,dict)):
                record[key+'_count']=len(value)
        if fn=='exact_external_byte_pair_call':
            candidates=loc.get('candidates',())
            record['candidate_formals']=[
                {'namespace':nominal(row[0]),'signature':nominal(tuple(row[10])) if row[10] else None,
                 'generic_arity':row[10].generic_arity if row[10] else None,
                 'params':bool(row[10] and row[10].params),
                 'optional':bool(row[10] and any(row[10].optional))}
                for row in candidates[:12]]
        if fn=='impossible_external_array_conversion':
            info=loc.get('info')
            record['class_metadata_known']=bool(info)
            record['class_kind']=info[0] if info else None
            record['implicit_operator_status']=info[14] if info and len(info)>14 else None
        if fn in ('result_array_scope_safe','cli_extension_absent'):
            bindings,name=loc.get('bindings'),loc.get('name')
            if bindings is not None and isinstance(name,str):
                obj=bindings.external_types.get('System.Object')
                global_names=obj[22] if obj and len(obj)>22 else None
                owners=obj[26] if obj and len(obj)>26 else None
                origins=owners.get(name) if isinstance(owners,dict) else None
                record['cli_inventory_complete']=isinstance(global_names,(list,tuple,set,frozenset))
                record['cli_name_present']=name in global_names if record['cli_inventory_complete'] else None
                record['cli_scope_inventory_complete']=isinstance(owners,dict)
                record['cli_name_origins']=list(origins[:12]) if isinstance(origins,(list,tuple)) else None
                record['cli_visible_conflicts']=sorted(set(origins)&active_scopes)[:12] if isinstance(origins,(list,tuple)) else None
                record['lexical_namespace_count']=len(active_scopes)
                record['source_extension_inventory_complete']=bool(bindings.source_extension_inventory_complete)
        return record

    def trace(frame,event,arg):
        fn=frame.f_code.co_name
        if event!='call' or fn not in HELPERS or Path(frame.f_code.co_filename).name not in (
                'csharp_extension_binding.py','csharp_receiver_binding.py','csharp_scalar_binding.py'):
            return None
        if fn in ('receiver','receiver_reference','external_expression_reference','scalar_arguments'):
            caller=frame.f_back.f_code.co_name if frame.f_back else ''
            if caller not in ('exact_external_byte_producer','external_array_invocation'):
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
    def wrapped(self,node,receiver,method,owner,raw,codec,bindings,aliases,namespaces):
        nonlocal active_scopes
        args=self,node,receiver,method,owner,raw,codec,bindings,aliases,namespaces
        caller=sys._getframe(1)
        file=str(caller.f_locals.get('file','')).replace('\\','/').removeprefix('./')
        if file!=trace_file:
            return original(*args)
        fn=node.child_by_field_name('function')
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

    ExtensionBindings.exact_external_byte_pair_call=wrapped
    def restore():
        ExtensionBindings.exact_external_byte_pair_call=original
    def report():
        return {'format':'exact-byte-pair-gates-v1','position':[trace_file,trace_line,trace_column],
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
