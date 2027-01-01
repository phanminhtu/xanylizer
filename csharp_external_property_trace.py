"""Bounded opt-in diagnostics for exact requested external property positions.

Trace the actual binding call, not a second source pass. Only curated
declaration identities, gate lines and proof statuses are retained; never
source text, AST objects, method bodies or entire member inventories.
"""
import json
from pathlib import Path,PurePosixPath
import sys

MAX_POSITIONS=16
MAX_EVENTS=64
TRACE_FUNCTIONS={
    'csharp_external_property_binding':{'bind_external_property','declared_external_receiver','external_owner',
                                        'exact_catalog_return_type','external_property_operation'},
    'csharp_external_source_property':{'source_external_property_owner','safe_source_class','direct_source_member',
                                       'exact_source_type'},
    'csharp_external_inherited':{'property','declaring_group'},
    'csharp_receiver_binding':{'scalar_member','linq_source_member_value'},
}


def _value(value,depth=0):
    if depth>2:
        return None
    if value is None or type(value) in (int,bool):
        return value
    if isinstance(value,str):
        return value[:512]
    if isinstance(value,(tuple,list)) and len(value)<=8:
        return [_value(v,depth+1) for v in value]
    return None


class PropertyTrace:
    def __init__(self,positions):
        if not isinstance(positions,list) or not 1<=len(positions)<=MAX_POSITIONS:
            raise ValueError('Trace requires 1–16 exact property positions.')
        self.positions={}
        for entry in positions:
            if not isinstance(entry,dict) or set(entry)!={'File','Line','Column'}:
                raise ValueError('Trace position requires File, Line, Column.')
            path,line,column=(entry[k] for k in ('File','Line','Column'))
            if (not isinstance(path,str) or not path or len(path)>512 or '\\' in path or ':' in path or
                    PurePosixPath(path).is_absolute() or '..' in PurePosixPath(path).parts or
                    PurePosixPath(path).as_posix()!=path or not path.endswith('.cs') or
                    type(line) is not int or type(column) is not int or min(line,column)<1):
                raise ValueError('Invalid trace coordinate.')
            key=path,line,column
            if key in self.positions:
                raise ValueError('Duplicate trace coordinate.')
            self.positions[key]={'File':path,'Line':line,'Column':column,'Status':'not_observed'}
        self.files={key[0] for key in self.positions}

    @classmethod
    def from_path(cls,path):
        p=Path(path)
        if p.stat().st_size>16*1024:
            raise ValueError('Trace position input too large.')
        return cls(json.loads(p.read_text(encoding='utf-8-sig')))

    def selected(self,file,raw,codec,name):
        if file not in self.files:
            return None
        from csharp_syntax import source_position
        at=source_position(raw,name,codec,file)
        return self.positions.get((file,at['line'],at['column']))

    def call(self,record,binder,node,method,owner,projected,codec,bindings,aliases,collector):
        if record['Status']!='not_observed':
            raise ValueError('Duplicate observation of traced property coordinate.')
        if sys.gettrace() is not None:
            raise ValueError('Property trace requires no existing debugger trace.')
        events=[]
        record.update(Status='observed',SourceOwner=owner,ReceiverKind=(
            node.child_by_field_name('expression').type if node.child_by_field_name('expression') else None),
            Events=events)
        def state(target,name=None):
            if not isinstance(target,str):
                return None
            inventory=getattr(bindings,'external_source_class_names',{})
            values=inventory.get(target)
            external=bindings.external_types.get(target)
            result={'Owner':target,'SourceClass':target in bindings.classes,
                    'SourceType':target in bindings.types,'ExternalKind':external[0] if external else None,
                    'IncompleteBase':target in bindings.incomplete_type_bases,
                    'Generic':bool(bindings.type_parameters.get(target)),
                    'Inventory':'absent' if target not in inventory else 'opaque' if values is None else 'complete',
                    'Base':_value(bindings.bases.get(target))}
            if name and isinstance(name,str):
                key=target,name
                result.update(NameInInventory=bool(values is not None and name in values),
                              ScalarEntry=key in bindings.scalar_members,
                              ScalarMember=_value(bindings.scalar_members.get(key)),
                              MemberReference=_value(bindings.members.get(key)),
                              MethodEntry=key in bindings.method_returns,
                              NestedName=key in bindings.nested_names)
            return result
        def trace(frame,event,arg):
            module=frame.f_globals.get('__name__')
            fn=frame.f_code.co_name
            if fn not in TRACE_FUNCTIONS.get(module,()):
                return None
            if event=='return' and len(events)<MAX_EVENTS:
                local=frame.f_locals
                entry={'Module':module,'Function':fn,'ReturnLine':frame.f_lineno,
                       'Succeeded':arg is not None and arg is not False}
                if isinstance(arg,str):
                    entry['ResultIdentity']=_value(arg)
                for key in ('owner','name','value_name','declaring','target','current','actual','spelling','value'):
                    item=local.get(key)
                    if isinstance(item,str):
                        entry[key]=_value(item)
                n=local.get('value_name') or local.get('name')
                relevant=[]
                for target in (local.get('declaring'),local.get('target'),local.get('current'),local.get('owner')):
                    if isinstance(target,str) and target not in relevant:
                        relevant.append(target)
                if relevant:
                    entry['States']=[state(target,n) for target in relevant[:4]]
                events.append(entry)
            return trace
        sys.settrace(trace)
        try:
            selected=binder(node,method,owner,projected,codec,bindings,aliases,collector)
        finally:
            sys.settrace(None)
        record['Selected']=bool(selected)
        if selected:
            row,operation=selected
            record['Target']={'MetadataOwner':row.get('MetadataOwner'),'MetadataName':row.get('MetadataName'),
                              'MetadataToken':row.get('MetadataToken'),'Operation':operation}
        record['Truncated']=len(events)>=MAX_EVENTS
        return selected

    def write(self,path,usage):
        data={'Format':'ExternalPropertyTrace/v1','SourceCommit':usage.get('SourceCommit'),
              'SourceFingerprint':usage.get('SourceFingerprint'),
              'CompilationFingerprint':usage.get('CompilationFingerprint'),
              'Positions':list(self.positions.values())}
        with Path(path).open('x',encoding='utf-8') as stream:
            json.dump(data,stream,ensure_ascii=False,sort_keys=True,indent=2)
            stream.write('\n')
