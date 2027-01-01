"""Read-only GetObjectValue cast hints from a pinned exact external sidecar.

No Roslyn runtime dependency and no apply authorization. The sidecar digest
identifies a trusted producer snapshot; it is not proof of provenance by itself.
"""
import difflib
import hashlib
import json
import re
from pathlib import Path

from csharp_external_catalog import external_member_catalog
from csharp_external_query import read_json
from csharp_external_usage import prepare_inputs, validate_sidecar, identity
from csharp_index_evidence import verify_tracked_source
from csharp_receiver_binding import SCOPED_EXPRESSIONS, local_scope_ranges
from csharp_syntax import parse_source, source_position

RUNTIME_HELPERS = 'System.Runtime.CompilerServices.RuntimeHelpers'
MEMBER = 'GetObjectValue'
DOC = 'M:' + RUNTIME_HELPERS + '.' + MEMBER + '(System.Object)'
FRAMEWORK_ASSEMBLIES = {'mscorlib': 'b77a5c561934e089', 'System.Runtime': 'b03f5f7f11d50a3a'}


def exact_runtime_helper(row):
    """Framework method identity, not merely namespace and spelling."""
    assembly = row.get('AssemblyIdentity', '')
    parts = assembly.split(', ')
    return (len(parts) == 4 and parts[0] in FRAMEWORK_ASSEMBLIES and
            parts[2] == 'Culture=neutral' and parts[3] == 'PublicKeyToken=' + FRAMEWORK_ASSEMBLIES[parts[0]] and
            row.get('MetadataOwner') == RUNTIME_HELPERS and row.get('MetadataName') == MEMBER and
            row.get('DocumentationId') == DOC and row.get('Kind') == 'Method' and
            row.get('IsStatic') is True and row.get('RequiredParameters') is True and
            row.get('ReturnType') == 'System.Object' and row.get('ParameterTypes') == ['System.Object'] and
            row.get('Attribution') == 'exact')


def nodes(root):
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.named_children))


def exact_object_local_or_parameter(value, raw, codec):
    """An ordinary explicit object declaration, with no capture or shadow."""
    def text(node):
        return raw[node.start_byte:node.end_byte].decode(codec) if node else ''
    if not value or value.type != 'identifier':
        return False
    current, blocks = value.parent, []
    while current and current.type != 'method_declaration':
        if current.type in SCOPED_EXPRESSIONS | {'switch_section','unsafe_statement','accessor_declaration','constructor_declaration'}:
            return False
        if current.type == 'block':
            blocks.append(current)
        current = current.parent
    if not current or current.has_error:
        return False
    method = current
    name = text(value).removeprefix('@')
    ranges = local_scope_ranges(method,raw,codec)
    if ranges is None:
        return False
    # The local scope inventory marks patterns, loops, local functions and
    # parameters as opaque; only one preceding ordinary block declaration
    # can prove a local, with no visible competing declaration.
    for block in blocks:
        matches=[]
        for stmt in block.named_children:
            if stmt.type!='local_declaration_statement':
                continue
            decl=next((n for n in stmt.named_children if n.type=='variable_declaration'),None)
            if not decl:
                continue
            variables=[n for n in decl.named_children if n.type=='variable_declarator']
            for variable in variables:
                if text(variable.child_by_field_name('name')).removeprefix('@')==name:
                    matches.append((stmt,decl,variables,variable))
        if not matches:
            continue
        if len(matches)!=1:
            return False
        stmt,decl,variables,variable=matches[0]
        visible=[r for r in ranges.get(name) or () if r[0]<=value.start_byte<r[1]]
        kind=decl.child_by_field_name('type')
        return bool(stmt.end_byte<=value.start_byte and len(variables)==1 and not stmt.has_error and
                    all(c.type in ('variable_declaration',';','comment') for c in stmt.children) and
                    kind and kind.type=='predefined_type' and text(kind)=='object' and
                    visible==[(block.start_byte,block.end_byte)])
    parameters=method.child_by_field_name('parameters')
    matches=[p for p in parameters.named_children if p.type=='parameter' and
             text(p.child_by_field_name('name')).removeprefix('@')==name] if parameters else []
    if len(matches)!=1:
        return False
    parameter=matches[0]
    kind=parameter.child_by_field_name('type')
    body=method.child_by_field_name('body')
    body_ranges=local_scope_ranges(body,raw,codec) if body else {}
    return bool(kind and kind.type=='predefined_type' and text(kind)=='object' and
                body_ranges is not None and name not in body_ranges and
                not any(c.type in ('modifier','ref','out','in','params','this','scoped') for c in parameter.children))


def ordinary_helper_qualifier(call, function, raw, codec, using_aliases):
    """Additional target-file guard; sidecar proves cross-file binding."""
    def text(node):
        return raw[node.start_byte:node.end_byte].decode(codec) if node else ''
    # Explicit ordinary short or global namespace spelling already accepted
    # by the Roslyn validator. Unqualified using-static lookup is not yet
    # an independently proved external static-sidecar shape.
    spelling=text(function)
    if spelling not in ('RuntimeHelpers.'+MEMBER,RUNTIME_HELPERS+'.'+MEMBER):
        return False
    root_name='RuntimeHelpers' if spelling.startswith('RuntimeHelpers.') else 'System'
    current=call.parent
    while current and current.type!='method_declaration':
        if current.type in SCOPED_EXPRESSIONS | {'switch_section','unsafe_statement','accessor_declaration','constructor_declaration'}:
            return False
        current=current.parent
    if not current:
        return False
    ranges=local_scope_ranges(current,raw,codec)
    if ranges is None or root_name in ranges:
        return False
    # Any visible same-spelled alias is a blocker. Cross-file aliases and
    # inherited/value/type shadows were independently checked by the pinned
    # producer's static binding and source/compilation fingerprints.
    if root_name in using_aliases:
        return False
    enclosing=current.parent
    while enclosing:
        if enclosing.type in ('class_declaration','struct_declaration','record_declaration'):
            if text(enclosing.child_by_field_name('name')).removeprefix('@')==root_name:
                return False
            body=enclosing.child_by_field_name('body')
            for child in body.named_children if body else ():
                name=child.child_by_field_name('name')
                if name and text(name).removeprefix('@')==root_name:
                    return False
                if child.type in ('field_declaration','event_field_declaration'):
                    for part in child.named_children:
                        if part.type=='variable_declaration':
                            for variable in part.named_children:
                                if variable.type=='variable_declarator' and text(variable.child_by_field_name('name')).removeprefix('@')==root_name:
                                    return False
        enclosing=enclosing.parent
    return True


def direct_reference_cast(call, raw, codec):
    parent=call.parent
    if not parent or parent.type!='cast_expression' or parent.child_by_field_name('value')!=call:
        return False
    kind=parent.child_by_field_name('type')
    if not kind:
        return False
    text=raw[kind.start_byte:kind.end_byte].decode(codec)
    if kind.type=='predefined_type':
        return text=='string'
    return kind.type=='array_type' and not any(n.type in ('pointer_type','function_pointer_type','ref_type') for n in nodes(kind))


def external_safe_cast_preview(project, evaluated, sidecar, expected_sha256, file, root=None, diff=False):
    project=Path(project).resolve()
    root=Path(root).resolve() if root else project.parent
    if root!=project.parent:
        raise ValueError('External preview requires the evaluated project source root.')
    path=(root/file).resolve()
    if not path.is_relative_to(root):
        raise ValueError('File is outside the project root.')
    relative=path.relative_to(root).as_posix()
    snapshot=Path(sidecar).read_bytes()
    digest=hashlib.sha256(snapshot).hexdigest()
    if digest!=expected_sha256:
        raise ValueError('External usage snapshot SHA-256 differs.')
    data=read_json(snapshot)
    validate_sidecar(data)
    fresh=prepare_inputs(project,evaluated)
    if any(data.get(key)!=value for key,value in fresh.items() if not key.startswith('_')):
        raise ValueError('External usage snapshot differs from the current evaluated/source/reference inputs.')
    if relative not in fresh['_raw_sources']:
        raise ValueError('File is not in evaluated Compile items.')
    # Independently decode the exact framework definition from current CLI
    # reference bytes. This is not a scan of other source declarations.
    evidence=json.loads(Path(evaluated).read_bytes())
    recatalog=external_member_catalog(evidence['Items']['ReferencePath'],project,
                                     {RUNTIME_HELPERS:[MEMBER]},resolve_forwarders=True)
    members=recatalog['Members']
    targets=[(i,row) for i,row in enumerate(data['Targets']) if exact_runtime_helper(row)]
    if (len(members)!=1 or not exact_runtime_helper(members[0]) or len(targets)!=1 or
            identity(targets[0][1])!=identity(members[0])):
        raise ValueError('Exact framework RuntimeHelpers.GetObjectValue definition is not proved.')
    target_id,target=targets[0]
    positions={(row['Line'],row['Column']) for row in data['Positions']
               if row['File']==relative and row['TargetId']==target_id and row['Operation']=='Invocation'}
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=fresh['_raw_sources'][relative]:
        raise ValueError('Source changed during preview.')
    verify_tracked_source(root,relative,raw)
    codec,tree=parse_source(raw)
    if codec!='utf-8' or tree.root_node.has_error:
        raise ValueError('External preview requires parseable UTF-8 source.')
    all_nodes=list(nodes(tree.root_node))
    conditional=any(node.type.startswith('preproc_') for node in all_nodes)
    edits,skipped=[],[]
    def text(node):
        return raw[node.start_byte:node.end_byte].decode(codec) if node else ''
    using_aliases={m[1] for node in all_nodes if node.type=='using_directive'
                   if (m:=re.match(r'(?:global\s+)?using\s+@?(\w+)\s*=',text(node)))}
    for call in all_nodes:
        if call.type!='invocation_expression':
            continue
        function=call.child_by_field_name('function')
        name=function.child_by_field_name('name') if function and function.type=='member_access_expression' else function
        if not name or name.type!='identifier' or text(name)!=MEMBER:
            continue
        pos=source_position(raw,name,codec,relative)
        args=call.child_by_field_name('arguments')
        arguments=[c for c in args.named_children if c.type!='comment'] if args else []
        values=[c for c in arguments[0].named_children if c.type!='comment'] if len(arguments)==1 else []
        reason=None
        if conditional:
            reason='unsupported_owner_or_condition'
        elif not ordinary_helper_qualifier(call,function,raw,codec,using_aliases):
            reason='unsupported_receiver_or_shadow'
        elif ((pos['line'],pos['column']) not in positions):
            reason='unverified_binding'
        elif (len(arguments)!=1 or arguments[0].type!='argument' or len(values)!=1 or values[0].type!='identifier' or
                arguments[0].child_by_field_name('name') or any(c.type in ('ref','out','in') for c in arguments[0].children) or
                any(n.type=='comment' for n in nodes(call))):
            reason='unsupported_argument_or_trivia'
        elif not direct_reference_cast(call,raw,codec):
            reason='unsupported_cast'
        elif not exact_object_local_or_parameter(values[0],raw,codec):
            reason='unverified_argument_type'
        if reason:
            skipped.append({'position':pos,'reason':reason})
        else:
            edits.append({'start_byte':call.start_byte,'end_byte':call.end_byte,
                          'text':'('+text(values[0])+')','shape':'cast','position':pos})
    # Pin physical inputs again, including references, before returning bytes.
    if prepare_inputs(project,evaluated)!=fresh or Path(sidecar).read_bytes()!=snapshot:
        raise ValueError('Compiler/source/sidecar inputs changed during preview.')
    result={'semantic':False,'evidence':'Exact Python external usage sidecar','file':relative,
            'sha256':fresh['_raw_sources'][relative],'edits':edits,'skipped':skipped,
            'writes_source':False,'SidecarSha256':digest,'CompilationFingerprint':fresh['CompilationFingerprint'],
            'TargetIdentity':{k:target[k] for k in ('MetadataOwner','MetadataToken','AssemblyIdentity','ModuleMvid','DefiningReference')},
            'Validated':False}
    if diff:
        after=raw
        for edit in reversed(edits):
            after=after[:edit['start_byte']]+edit['text'].encode(codec)+after[edit['end_byte']:]
        result['diff']=''.join(difflib.unified_diff(raw.decode(codec).removeprefix('\ufeff').splitlines(keepends=True),
                     after.decode(codec).removeprefix('\ufeff').splitlines(keepends=True),fromfile=relative,tofile=relative))
    return result
