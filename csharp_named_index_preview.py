"""Read-only named-argument hints from a fresh Python Syntax V2 source index.

The index records candidate source invocations, not compiler binding. This
module independently requires a narrow exact lexical receiver and primitive
identity signature before proposing edit bytes. It never authorizes apply.
"""
import difflib
import hashlib
import re
import struct
from pathlib import Path

from csharp_method_candidates import SCALAR_TYPES
from csharp_index_evidence import verify_tracked_source
from csharp_preprocessor import preprocess, symbol_names
from csharp_scalar_binding import numeric_literal_type
from csharp_receiver_binding import local_names
from csharp_syntax import parse_source, source_position
from csharp_type_uses import TYPE_DECLARATIONS
from project_evidence import local_path, msbuild_evidence
from query_index import Index


def nodes(root):
    """Walk one already verified source file."""
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.named_children))



def conditional_method_spans(raw, tree, symbols):
    """Allow only balanced, statement-block-local conditionals in ordinary methods.

    Return method spans that must not supply preview candidates. Declarations,
    using directives, projected coordinates and all other directives stay
    outside this proof. The evaluated projection must independently parse.
    """
    if tree.root_node.has_error:
        return None
    stack, spans, directive_lines = [], set(), []
    for node in nodes(tree.root_node):
        if not node.type.startswith('preproc_'):
            continue
        if node.type in ('preproc_region','preproc_endregion'):
            directive_lines.append((node.type.removeprefix('preproc_'),node.start_point.row+1))
            continue
        if node.type == 'preproc_arg' and node.parent and node.parent.type in ('preproc_region','preproc_endregion'):
            continue
        if node.type not in ('preproc_if','preproc_endif') or not node.parent or node.parent.type != 'block':
            return None
        method = node.parent
        while method and method.type not in ('method_declaration','constructor_declaration','accessor_declaration',
                                             'local_function_statement','lambda_expression','anonymous_method_expression'):
            method = method.parent
        if not method or method.type != 'method_declaration':
            return None
        span = method.start_byte, method.end_byte
        directive_lines.append((node.type.removeprefix('preproc_'),node.start_point.row+1))
        if node.type == 'preproc_if':
            # The raw parser must see a standalone directive, not a wrapper
            # around declaration or syntax whose scope could cross the block.
            if [c.type for c in node.children] != ['if','identifier']:
                return None
            stack.append((node.parent.id,span))
        elif not stack or stack.pop() != (node.parent.id,span):
            return None
        spans.add(span)
    if stack:
        return None
    if not spans:
        return spans
    try:
        projected, evidence = preprocess(raw,symbols)
        _, projected_tree = parse_source(projected)
    except (ValueError, UnicodeError):
        return None
    if (projected_tree.root_node.has_error or len(projected) != len(raw) or
            [(d['name'],d['line']) for d in evidence['directives']] != directive_lines):
        return None
    def method_spans(t):
        return {(n.start_byte,n.end_byte) for n in nodes(t.root_node) if n.type == 'method_declaration'}
    # The evaluated projection must preserve every declaration extent. No
    # invocation in a conditional-bearing method is proposed in either branch.
    return spans if method_spans(tree) == method_spans(projected_tree) else None

def indexed_named_preview(project, evaluated, file, index_path, root=None, diff=False):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    index = Index(index_path)
    data = index.data
    if (data.get('Format') != 2 or data.get('Engine') != 'PythonTreeSitter' or
            data.get('AnalysisLevel') != 'Syntax' or data.get('Project') != project.name or
            not project.is_file() or project.parent != root or
            (index.path.parent / data.get('SourceRoot', '')).resolve() != root or
            data.get('WorkspaceDiagnostics') or data.get('CompilerErrors') or
            not index.query('status')['fresh']):
        raise ValueError('A fresh Python Syntax V2 index for this project is required.')
    hashes = data.get('PythonSyntaxSources')
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError('The syntax index has no source hashes.')
    # Verify the same supplied compile list and preprocessor options without
    # re-evaluating the project or opening unrelated source for this feature.
    evidence = msbuild_evidence(evaluated, project)
    compile_items = evidence['items'].get('Compile')
    if compile_items is None or 'DefineConstants' not in evidence['properties']:
        raise ValueError('Evaluated Compile items and DefineConstants are required.')
    files = []
    for row in compile_items:
        path = local_path(row.get('FullPath') or row['Identity'], project.parent)
        if not path or not path.is_relative_to(root):
            raise ValueError('An evaluated source lies outside the project.')
        files.append(path.relative_to(root).as_posix())
    if (len(files) != len(set(files)) or set(files) != set(hashes) or
            sorted(symbol_names(evidence['properties']['DefineConstants'])) !=
            sorted(data.get('PythonDefineConstants', []))):
        raise ValueError('The evaluated inputs differ from the syntax index.')

    documents, conditional_methods = {}, {}
    def read(name):
        if name not in hashes:
            raise ValueError('Source is absent from the syntax index: ' + name)
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise ValueError('Source is outside the project.')
        if name not in documents:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != hashes[name]:
                raise ValueError('Source changed since indexing: ' + name)
            verify_tracked_source(root,name,raw)
            codec, tree = parse_source(raw)
            spans = conditional_method_spans(raw,tree,symbol_names(evidence['properties']['DefineConstants']))
            conditional_methods[name] = spans
            documents[name] = raw, codec, tree if spans is not None else None
        return documents[name]

    path = (root / file).resolve()
    if not path.is_relative_to(root):
        raise ValueError('File is outside the project root.')
    relative = path.relative_to(root).as_posix()
    raw, codec, tree = read(relative)

    def text(node, source=raw, encoding=codec):
        return source[node.start_byte:node.end_byte].decode(encoding) if node else ''

    def position(node, source, encoding, name):
        pos = source_position(source,node,encoding,name)
        return pos['line'],pos['column']

    type_entries = {r[0]: r for r in data['Types']}
    # Only source types whose verified index shard covers this particular
    # file are candidates for the lexical caller owner.
    caller_types = [r[0] for r in data['Types'] if len(r) > 8 and relative in r[8]]
    anchor_cache, method_cache, group_cache = {}, {}, {}
    def type_anchor(declaration, source, encoding, name, candidates):
        ident = declaration.child_by_field_name('name')
        if not ident:
            return None
        line,column = position(ident,source,encoding,name)
        key = name,line,column,tuple(candidates)
        if key in anchor_cache:
            return anchor_cache[key]
        matches = []
        for owner in candidates:
            if (chr(96) in owner or '+' in owner or owner.startswith('file:') or
                    owner.rpartition('.')[2] != text(ident,source,encoding).removeprefix('@')):
                continue
            for item in index.at(owner,name,line,column,limit=0)['items']:
                symbol = item.get('symbol') or {}
                if item['relation'] == 'declaration' and symbol.get('kind') == 'NamedType' and symbol.get('id'):
                    matches.append((owner,symbol['id']))
        anchor_cache[key] = matches[0] if len(matches) == 1 else None
        return anchor_cache[key]

    def positional_parameters(method, source, encoding, allow_optional=False):
        params = method.child_by_field_name('parameters')
        if (not params or any(c.type in ('type_parameter_list','explicit_interface_specifier') for c in method.named_children) or
                any(c.type == 'params' for c in params.children)):
            return None
        result, optional_seen = [], False
        for param in params.named_children:
            if param.type == 'comment':
                continue
            kind, name = param.child_by_field_name('type'),param.child_by_field_name('name')
            children = [c for c in param.children if c.type != 'comment']
            if param.type != 'parameter' or not kind or not name or name.type != 'identifier':
                return None
            optional = False
            if children != [kind,name]:
                if (not allow_optional or len(children) != 4 or children[:2] != [kind,name] or
                        children[2].type != '=' or not children[3].is_named):
                    return None
                value = children[3]
                # Only transparent literal/default optional declarations,
                # never opaque constant expressions or attributes/modifiers.
                literal = value.type in ('integer_literal','real_literal','boolean_literal','character_literal',
                    'string_literal','verbatim_string_literal','raw_string_literal','null_literal','default_expression','default_literal')
                if value.type == 'prefix_unary_expression':
                    parts = [c for c in value.children if c.type != 'comment']
                    literal = (len(parts) == 2 and parts[0].type in ('+','-') and
                               parts[1].type in ('integer_literal','real_literal'))
                if not literal:
                    return None
                optional = True
            if optional_seen and not optional:
                return None
            optional_seen |= optional
            spelling = text(name,source,encoding)
            if not spelling.removeprefix('@').isidentifier():
                return None
            result.append((text(kind,source,encoding),spelling,kind,optional))
        return result if len({n.removeprefix('@') for _,n,_,_ in result}) == len(result) else None

    def ordinary_parameters(method, source, encoding):
        result = positional_parameters(method,source,encoding)
        return [p[:3] for p in result] if result is not None else None

    def accepts_positional_count(signature,count):
        return (signature is not None and count <= len(signature) and
                all(p[3] for p in signature[count:]))

    def same_lexical_nominal(kind, spelling):
        # Only a direct ordinary identifier in a type position. No var,
        # dynamic, generic/array/pointer/function types or opaque escapes.
        if (kind and kind.type=='identifier' and re.fullmatch(r'[A-Za-z_]\w*',spelling,flags=re.ASCII) and
                spelling not in ('var','dynamic','nint','nuint')):
            return ('same_lexical_nominal',spelling)
        return None

    def literal_kind(node):
        if node.type in ('integer_literal','real_literal'):
            return numeric_literal_type(node.type,text(node))
        if node.type in ('string_literal','verbatim_string_literal','raw_string_literal'):
            return 'string' if not text(node).lower().endswith('u8') else None
        return {'boolean_literal':'bool','character_literal':'char'}.get(node.type)

    def references(owner,node,kind='SyntaxInvocation'):
        line,column = position(node,raw,codec,relative)
        return [item for item in index.at(owner,relative,line,column,limit=0)['items']
                if item.get('relation') == 'reference' and item.get('kind') == kind]

    local_cache = {}
    def explicit_local(name, at, method):
        # A single explicitly typed local, declared in an enclosing block
        # or the same switch section before the use, or a single ordinary
        # using statement's declared resource inside its block. No ref,
        # deconstruction, multiple declarations or sibling-section guess.
        key = method.id,name
        if key not in local_cache:
            matches = [n for n in nodes(method) if n.type=='variable_declarator' and
                       text(n.child_by_field_name('name')).removeprefix('@')==name]
            local_cache[key] = matches[0] if len(matches)==1 else None
        variable = local_cache[key]
        if variable is None or not variable.parent or not variable.parent.parent:
            return None
        declaration,statement = variable.parent,variable.parent.parent
        kind = declaration.child_by_field_name('type')
        if (declaration.type!='variable_declaration' or not kind or
                kind.type not in ('predefined_type','identifier','qualified_name','alias_qualified_name') or
                len([n for n in declaration.named_children if n.type=='variable_declarator'])!=1):
            return None
        if statement.type=='local_declaration_statement':
            scope=statement.parent
            if (not scope or scope.type not in ('block','switch_section') or statement.end_byte>at.start_byte or
                    any(c.type not in ('variable_declaration',';','comment') for c in statement.children)):
                return None
        elif statement.type=='using_statement':
            scope=statement.child_by_field_name('body')
            parts=[c.type for c in statement.children if c.type!='comment']
            if (not scope or scope.type!='block' or declaration.end_byte>at.start_byte or
                    parts!=['using','(','variable_declaration',')','block']):
                return None
        else:
            return None
        current = at.parent
        while current and current != scope:
            if current.type in ('lambda_expression','anonymous_method_expression','local_function_statement','query_expression'):
                return None
            current=current.parent
        if current!=scope:
            return None
        return text(kind),kind,variable

    external_names = None
    external_names_loaded = False
    def external_simple_names():
        # Imported nominal declarations require an independent collision
        # guard. Use only the evaluated, indexed, hash-verified reference
        # set, never scan other project source to infer an import.
        nonlocal external_names,external_names_loaded
        if external_names_loaded:
            return external_names
        external_names_loaded = True
        from csharp_assembly_types import assembly_types
        names,seen = set(),{}
        expected = data.get('ReferenceAssemblies')
        if not isinstance(expected,dict):
            return None
        try:
            for row in evidence['items'].get('ReferencePath',()):
                aliases=row.get('Aliases','')
                if aliases and 'global' not in {a.strip() for a in aliases.split(',')}:
                    continue
                path = (root / (row.get('FullPath') or row['Identity'])).resolve()
                key=str(path)
                if key in seen:
                    continue
                contents=path.read_bytes()
                digest=hashlib.sha256(contents).hexdigest()
                if digest!=expected.get(key):
                    return None
                seen[key]=digest
                names.update(n.rsplit('.',1)[-1].rsplit('+',1)[-1].split(chr(96),1)[0]
                             for n in assembly_types(contents))
        except (OSError,ValueError,UnicodeError,struct.error,OverflowError):
            return None
        if seen!=expected:
            return None
        external_names=names
        return names

    def nominal_type_matches(kind,target,caller,caller_owner):
        spelling=text(kind).removeprefix('@')
        if spelling=='global::'+target:
            return True
        if (spelling!=target.rpartition('.')[2] or kind.type!='identifier' or
                any(c.type=='base_list' or c.type=='modifier' and text(c)=='partial'
                    for c in caller.named_children) or
                any(n.type=='using_directive' and '=' in text(n) for n in nodes(tree.root_node)) or
                any(n.type in TYPE_DECLARATIONS and n!=caller and
                    text(n.child_by_field_name('name')).removeprefix('@')==spelling for n in nodes(caller))):
            return False
        # Same-namespace declarations retain the existing exact-source
        # receiver rule. Imported names additionally must be unique across
        # all indexed source and globally visible CLI type names.
        if target.rpartition('.')[0]==caller_owner.rpartition('.')[0]:
            return True
        candidates = [n for n in type_entries if n.rsplit('.',1)[-1].rsplit('+',1)[-1].split(chr(96),1)[0]==spelling]
        externals=external_simple_names()
        if candidates!=[target] or externals is None or spelling in externals:
            return False
        target_ns=target.rpartition('.')[0]
        current=caller.parent
        scopes={tree.root_node.id}
        while current:
            if current.type=='declaration_list' and current.parent and current.parent.type in ('namespace_declaration','file_scoped_namespace_declaration'):
                scopes.add(current.id)
            if current.type=='file_scoped_namespace_declaration':
                scopes.add(current.id)
            current=current.parent
        return any(n.type=='using_directive' and n.parent and n.parent.id in scopes and
                   re.fullmatch(r'(?:global\s+)?using\s+(?:global::)?'+re.escape(target_ns)+r'\s*;',text(n))
                   for n in nodes(tree.root_node))

    property_cache,property_anchors={},{}
    def exact_source_property(member, owner, caller, declared_kind):
        # Require the already-selected exact read on both index shards,
        # then prove the declared public, nonstatic scalar getter at the
        # exact source anchor. The indexed candidate alone is insufficient.
        refs=references(owner,member,'SyntaxRead')
        if len(refs)!=1:
            return None
        symbol=refs[0].get('symbol') or {}
        target=symbol.get('type')
        if (symbol.get('kind')!='Property' or target not in type_entries or
                any(c in target for c in ('+',chr(96),'<')) or target.startswith('file:') or
                not nominal_type_matches(declared_kind,target,caller,owner)):
            return None
        reverse=references(target,member,'SyntaxRead')
        if (len(reverse)!=1 or (reverse[0].get('symbol') or {}).get('name')!=symbol.get('name') or
                (reverse[0].get('owner') or {}).get('type')!=owner):
            return None
        target_id=reverse[0]['symbol'].get('id')
        if not target_id:
            return None
        if target_id in property_cache:
            return property_cache[target_id]
        if target not in group_cache:
            group_cache[target]=index.query('members',target,limit=0,detail=True)
        groups=group_cache[target]
        candidates=[r for r in groups[0]['items'] if r['name']==text(member).removeprefix('@')] if len(groups)==1 else []
        if len(candidates)!=1 or candidates[0]['id']!=target_id or candidates[0].get('kind')!='Property':
            property_cache[target_id]=None
            return None
        result=None
        details=index.query('symbol',target_id,detail=True,limit=0)
        if len(details)==1 and len(details[0].get('declarations',[]))==1:
            target_file,line,col=details[0]['declarations'][0]
            source,encoding,target_tree=read(target_file)
            if target_tree is not None:
                if target_file not in property_anchors:
                    anchors={}
                    for n in nodes(target_tree.root_node):
                        if n.type=='property_declaration' and n.child_by_field_name('name'):
                            at=position(n.child_by_field_name('name'),source,encoding,target_file)
                            anchors.setdefault(at,[]).append(n)
                    property_anchors[target_file]=anchors
                matches=property_anchors[target_file].get((line,col),[])
                if len(matches)==1:
                    prop=matches[0]
                    cls=prop.parent.parent if prop.parent else None
                    anchor=type_anchor(cls,source,encoding,target_file,[target]) if cls and cls.type=='class_declaration' else None
                    kind=prop.child_by_field_name('type')
                    accessors=prop.child_by_field_name('accessors')
                    getters=[n for n in accessors.named_children if n.type=='accessor_declaration' and
                             text(n.child_by_field_name('name'),source,encoding)=='get'] if accessors else []
                    modifiers={text(c,source,encoding) for c in prop.named_children if c.type=='modifier'}
                    if (anchor and kind and kind.type=='predefined_type' and text(kind,source,encoding) in SCALAR_TYPES and
                            'public' in modifiers and not modifiers&{'static','override','abstract','extern'} and
                            len(getters)==1 and not any(c.type=='modifier' for c in getters[0].named_children) and
                            not any(c.type=='explicit_interface_specifier' for c in prop.named_children)):
                        result=text(kind,source,encoding)
        property_cache[target_id]=result
        return result

    skipped, edits = {}, []
    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    if tree is None:
        skip('unsupported_source_projection_or_syntax')
    else:
        for call in nodes(tree.root_node):
            if call.type != 'invocation_expression':
                continue
            function = call.child_by_field_name('function')
            receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
            unqualified = bool(function and function.type == 'identifier')
            own_this = bool(receiver and receiver.type=='this')
            own_unqualified = unqualified or own_this
            member = function if unqualified else function.child_by_field_name('name') if receiver else None
            args = call.child_by_field_name('arguments')
            rows = [c for c in args.named_children if c.type != 'comment'] if args else []
            if not rows:
                continue
            if (not own_unqualified and (not receiver or receiver.type != 'identifier') or
                    not member or member.type != 'identifier'):
                skip('unsupported_call_shape')
                continue
            # The explicit instance-parameter route remains confined to a
            # direct call/return in the ordinary method body. Static source
            # qualification can independently survive nested if/switch/loop
            # blocks, but not anonymous, local function or query scopes.
            block = call.parent.parent if call.parent and call.parent.type in ('expression_statement','return_statement') else None
            method = call.parent
            while method and method.type not in ('method_declaration','lambda_expression',
                    'anonymous_method_expression','local_function_statement','query_expression',
                    'constructor_declaration','accessor_declaration','property_declaration'):
                method = method.parent
            caller = method.parent.parent if method and method.type == 'method_declaration' and method.parent else None
            if (not caller or caller.type != 'class_declaration' or
                    any(c.type == 'type_parameter_list' for c in caller.named_children)):
                skip('unsupported_scope')
                continue
            if (method.start_byte,method.end_byte) in conditional_methods[relative]:
                skip('conditional_caller_body')
                continue
            caller_anchor = type_anchor(caller,raw,codec,relative,caller_types)
            formal = ordinary_parameters(method,raw,codec)
            if not caller_anchor or formal is None:
                skip('unverified_caller_or_receiver')
                continue
            parameters = {n.removeprefix('@'):(t,k) for t,n,k in formal}
            receiver_name = text(member if own_unqualified else receiver).removeprefix('@')
            receiver_local = explicit_local(receiver_name,call,method) if not own_unqualified and receiver_name not in parameters else None
            static_qualifier = not own_unqualified and receiver_name not in parameters and receiver_local is None
            if not own_unqualified and not static_qualifier and (not block or block.type != 'block' or method.child_by_field_name('body') != block):
                skip('unsupported_scope')
                continue
            static_caller = any(c.type == 'modifier' and text(c) == 'static' for c in method.named_children)
            if own_unqualified:
                # An exactly indexed own method may have a
                # same-named inherited method, but with an applicable
                # own identity prefix signature it wins ordinary lookup. Reject
                # all local/delegate/opaque lexical blockers first.
                names = local_names(method,raw,codec)
                if names is None or (not own_this and receiver_name in names) or own_this and static_caller:
                    skip('own_method_lexical_shadow_or_static_context')
                    continue
            if static_qualifier:
                # Do not reinterpret a value, field, nested type or method
                # as a source type qualifier. Check every lexical blocker,
                # not just the names of the current formal parameters.
                names = local_names(method,raw,codec)
                body = caller.child_by_field_name('body')
                own_members = {text(n.child_by_field_name('name')).removeprefix('@')
                               for n in body.named_children if n.child_by_field_name('name')} if body else set()
                own_fields = {text(n.child_by_field_name('name')).removeprefix('@')
                              for n in nodes(body) if n.type == 'variable_declarator' and
                              n.parent and n.parent.parent and n.parent.parent.type in ('field_declaration','event_field_declaration')} if body else set()
                if (names is None or receiver_name in names | own_members | own_fields or
                        any(c.type == 'base_list' or c.type == 'modifier' and text(c) == 'partial'
                            for c in caller.named_children)):
                    skip('static_qualifier_shadow')
                    continue
            values = [r for r in rows if r.type == 'argument' and not r.child_by_field_name('name') and
                      len([c for c in r.children if c.type != 'comment']) == 1]
            if len(values) != len(rows):
                skip('unsupported_argument_shape')
                continue
            operands = [next(c for c in r.children if c.type != 'comment') for r in values]
            caller_owner=caller_anchor[0]
            protected={receiver_name}
            permitted_locals={receiver_local[2].id} if receiver_local else set()
            def lexical_kind(node):
                name=text(node).removeprefix('@')
                protected.add(name)
                if name in parameters:
                    return parameters[name][0],parameters[name][1]
                local=explicit_local(name,node,method)
                if not local:
                    return None,None
                permitted_locals.add(local[2].id)
                return local[:2]
            def own_field_kind(node):
                # A plain, exact own field in a complete nonpartial caller.
                # Never reinterpret an unresolved local, parameter, or inherited field.
                name=text(node).removeprefix('@')
                names=local_names(method,raw,codec)
                if (names is None or name in names or name in parameters or
                        any(c.type=='base_list' or c.type=='modifier' and text(c)=='partial'
                            for c in caller.named_children)):
                    return None
                decls=index.query('symbol',caller_anchor[1],detail=True,limit=0)
                if len(decls)!=1 or len(decls[0].get('declarations',[]))!=1:
                    return None
                body=caller.child_by_field_name('body')
                matches=[]
                for row in body.named_children if body else ():
                    if row.type!='field_declaration':
                        continue
                    for variable in nodes(row):
                        if (variable.type=='variable_declarator' and
                                text(variable.child_by_field_name('name')).removeprefix('@')==name and
                                variable.parent and variable.parent.parent==row and
                                variable.parent.type=='variable_declaration'):
                            matches.append((row,variable))
                if len(matches)!=1:
                    return None
                field,variable=matches[0]
                k=variable.parent.child_by_field_name('type')
                modifiers={text(c) for c in field.named_children if c.type=='modifier'}
                if (not k or k.type!='predefined_type' or text(k) not in SCALAR_TYPES or
                        modifiers-{'private','readonly','static','volatile'} or
                        static_caller and 'static' not in modifiers):
                    return None
                refs=references(caller_owner,node,'SyntaxRead')
                if len(refs)!=1 or (refs[0].get('symbol') or {}).get('kind')!='Field' or (
                        refs[0].get('symbol') or {}).get('type')!=caller_owner:
                    return None
                field_id=refs[0]['symbol'].get('id')
                # For same-owner references, compare the selected source id
                # against the exact field name declaration at this position.
                line,col=position(variable.child_by_field_name('name'),raw,codec,relative)
                anchors=[r for r in index.at(caller_owner,relative,line,col,limit=0)['items']
                         if r.get('relation')=='declaration' and (r.get('symbol') or {}).get('kind')=='Field']
                if (len(anchors)!=1 or not field_id or anchors[0]['symbol'].get('id')!=field_id):
                    return None
                return text(k)
            def argument_kind(node):
                if node.type=='identifier':
                    value,kind=lexical_kind(node)
                    if kind and kind.type=='predefined_type':
                        return value
                    if own_unqualified and kind:
                        return same_lexical_nominal(kind,value)
                    return own_field_kind(node) if not kind else None
                if node.type=='binary_expression' and text(node.child_by_field_name('operator'))=='+':
                    left,right=node.child_by_field_name('left'),node.child_by_field_name('right')
                    # Only two independently proved strings: no object,
                    # dynamic, user-defined operator or conversion guess.
                    return 'string' if left and right and argument_kind(left)==argument_kind(right)=='string' else None
                if node.type=='member_access_expression':
                    root_node,member_node=node.child_by_field_name('expression'),node.child_by_field_name('name')
                    if not root_node or root_node.type!='identifier' or not member_node or member_node.type!='identifier':
                        return None
                    value,kind=lexical_kind(root_node)
                    return exact_source_property(member_node,caller_owner,caller,kind) if kind else None
                return literal_kind(node)
            kinds=[argument_kind(n) for n in operands]
            if any(k not in SCALAR_TYPES and not isinstance(k,tuple) for k in kinds):
                skip('unsupported_argument_type')
                continue
            # Reject any other lexical declaration of the receiver or an
            # argument parameter, even in unsupported scopes.
            parameter_nodes = {n.id for n in method.child_by_field_name('parameters').named_children}
            shadow = any(n.id not in parameter_nodes and n.id not in permitted_locals and n.type in (
                'parameter','variable_declarator','declaration_expression','declaration_pattern','type_parameter',
                'catch_declaration','local_function_statement','foreach_statement','implicit_parameter') and
                text(n if n.type == 'implicit_parameter' else n.child_by_field_name('left' if n.type == 'foreach_statement' else 'name')).removeprefix('@') in protected
                for n in nodes(method))
            if shadow:
                skip('lexical_shadow')
                continue
            caller_owner = caller_anchor[0]
            source_refs = references(caller_owner,member)
            if len(source_refs) != 1:
                skip('missing_or_ambiguous_invocation')
                continue
            source_symbol = source_refs[0].get('symbol') or {}
            target_type = source_symbol.get('type')
            if (source_symbol.get('kind') != 'Method' or target_type not in type_entries or
                    (target_type == caller_owner) != own_unqualified or any(c in target_type for c in ('+',chr(96),'<')) or
                    target_type.startswith('file:')):
                skip('unsupported_target')
                continue
            receiver_type = (receiver_name if static_qualifier or own_unqualified else
                             receiver_local[0] if receiver_local else parameters[receiver_name][0])
            # Exact global qualification or a simple source type in the
            # caller's own namespace. The latter excludes inherited/nested
            # type lookup and aliases in this file.
            same_namespace = (target_type.rpartition('.')[0] == caller_owner.rpartition('.')[0] and
                              receiver_type == target_type.rpartition('.')[2] and
                              not any(c.type == 'base_list' or c.type == 'modifier' and text(c) == 'partial'
                                      for c in caller.named_children) and
                              not any(n.type == 'using_directive' and '=' in text(n) for n in nodes(tree.root_node)) and
                              not any(n.type in TYPE_DECLARATIONS and n != caller and
                                      text(n.child_by_field_name('name')) == receiver_type for n in nodes(caller)))
            if not own_unqualified and receiver_type != 'global::' + target_type and not same_namespace:
                skip('unverified_static_receiver_type')
                continue
            target_refs = references(target_type,member)
            if (len(target_refs) != 1 or (target_refs[0].get('symbol') or {}).get('name') != source_symbol.get('name') or
                    (target_refs[0].get('owner') or {}).get('type') != caller_owner):
                skip('unverified_target_reference')
                continue
            target_id = target_refs[0]['symbol'].get('id')
            details = index.query('symbol',target_id,detail=True,limit=0) if target_id else []
            if len(details) != 1 or len(details[0].get('declarations',[])) != 1:
                skip('unverified_target_declaration')
                continue
            target_file,target_line,target_col = details[0]['declarations'][0]
            target_raw,target_codec,target_tree = read(target_file)
            if target_tree is None:
                skip('unsupported_target_projection_or_syntax')
                continue
            if target_file not in method_cache:
                anchors = {}
                for n in nodes(target_tree.root_node):
                    if n.type == 'method_declaration' and n.child_by_field_name('name'):
                        anchor = position(n.child_by_field_name('name'),target_raw,target_codec,target_file)
                        anchors.setdefault(anchor,[]).append(n)
                method_cache[target_file] = anchors
            matches = method_cache[target_file].get((target_line,target_col),[])
            if len(matches) != 1:
                skip('unverified_target_declaration')
                continue
            target_method = matches[0]
            if (target_method.start_byte,target_method.end_byte) in conditional_methods[target_file]:
                skip('conditional_target_body')
                continue
            target_class = target_method.parent.parent if target_method.parent else None
            target_class_anchor = (type_anchor(target_class,target_raw,target_codec,target_file,[target_type])
                                   if target_class and target_class.type == 'class_declaration' else None)
            declarations = index.query('symbol',target_class_anchor[1],detail=True,limit=0) if target_class_anchor else []
            if target_type not in group_cache:
                group_cache[target_type] = index.query('members',target_type,limit=0,detail=True)
            groups = group_cache[target_type]
            group = [r for r in groups[0]['items'] if r['name'] == text(member).removeprefix('@')] if len(groups) == 1 else []
            modifiers = {text(c,target_raw,target_codec) for c in target_method.named_children if c.type == 'modifier'}
            target_modifiers = {text(c,target_raw,target_codec) for c in target_class.named_children if c.type == 'modifier'} if target_class else set()
            name = text(target_method.child_by_field_name('name'),target_raw,target_codec).removeprefix('@')
            if (not target_class_anchor or len(declarations) != 1 or len(declarations[0].get('declarations',[])) != 1 or
                    'partial' in target_modifiers or not group or name != text(member).removeprefix('@') or
                    not own_unqualified and 'public' not in modifiers or modifiers & {'override','abstract','partial','extern'}):
                skip('incomplete_or_competing_source_group')
                continue
            group_methods = [n for n in target_class.child_by_field_name('body').named_children
                             if n.type == 'method_declaration' and text(n.child_by_field_name('name'),target_raw,target_codec).removeprefix('@') == name]
            if not static_qualifier:
                if (own_unqualified and (target_class_anchor != caller_anchor or static_caller and 'static' not in modifiers or
                                         own_this and 'static' in modifiers) or
                        not own_unqualified and 'static' in modifiers or
                        len(group) != 1 or group[0]['id'] != target_id or len(group_methods) != 1):
                    skip('incomplete_or_competing_source_group')
                    continue
            else:
                # A complete source static class group can contain
                # overloads with different required/optional counts.
                # Exactly one ordinary signature must accept this many
                # positionals; all others are provably inapplicable.
                if ('static' not in target_modifiers or 'static' not in modifiers or
                        len(group_methods) != len(group) or target_id not in {r['id'] for r in group}):
                    skip('incomplete_or_competing_static_group')
                    continue
                locations = [row.get('declarations',[]) for row in group]
                if (any(row.get('kind') != 'Method' for row in group) or
                        any(len(loc) != 1 or loc[0][0] != target_file for loc in locations) or
                        {tuple(loc[0][1:]) for loc in locations} !=
                        {position(n.child_by_field_name('name'),target_raw,target_codec,target_file) for n in group_methods}):
                    skip('incomplete_or_competing_static_group')
                    continue
                applicable, complete = [], True
                for candidate in group_methods:
                    candidate_modifiers = {text(c,target_raw,target_codec) for c in candidate.named_children if c.type == 'modifier'}
                    candidate_signature = positional_parameters(candidate,target_raw,target_codec,allow_optional=True)
                    if (not {'public','static'} <= candidate_modifiers or
                            candidate_modifiers & {'override','abstract','partial','extern'} or candidate_signature is None):
                        complete = False
                        break
                    if accepts_positional_count(candidate_signature,len(rows)):
                        applicable.append(candidate)
                if not complete:
                    skip('incomplete_or_competing_static_group')
                    continue
                if len(applicable) != 1 or applicable[0] != target_method:
                    skip('static_same_arity_competitor')
                    continue
            signature = positional_parameters(target_method,target_raw,target_codec,
                                              allow_optional=own_unqualified or static_qualifier)
            # For a same-class, same-file ordinary method, caller and
            # target formal type positions have the identical lexical type
            # lookup context. Both methods exclude generic parameters;
            # the existing full exact own-group/anchor checks still apply.
            # This is identity only, never conversion or external lookup.
            same_context = (own_unqualified and target_class_anchor==caller_anchor and target_file==relative)
            def formal_kind(spelling,node):
                if node.type=='predefined_type':
                    return spelling
                return same_lexical_nominal(node,spelling) if same_context else None
            if (not accepts_positional_count(signature,len(rows)) or
                    [formal_kind(t,k) for t,_,k,_ in signature[:len(rows)]] != kinds):
                skip('unsupported_or_nonidentity_signature')
                continue
            edits.extend({'byte':arg.start_byte,'text':formal_name + ': '} for arg,(_,formal_name,_,_) in zip(rows,signature))

    # Every source file actually opened is hash checked again; the verified
    # index stamp must remain stable during preview.
    for name in documents:
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != hashes[name]:
            raise ValueError('Source changed during preview: ' + name)
    if index._stamp() != index.stamp:
        raise ValueError('Index changed during preview.')
    if len({e['byte'] for e in edits}) != len(edits):
        raise ValueError('Duplicate insertion offsets.')
    edits.sort(key=lambda e:e['byte'])
    output = {'semantic':False,'evidence':'Python Syntax V2 source invocation candidates',
              'writes_source':False,'compiler_validation_required':True,'file':relative,'sha256':hashes[relative],
              'edits':edits,'skipped_calls':sum(skipped.values()),'skipped_reasons':skipped}
    if diff:
        from csharp_named_preview import apply_insertions
        after = apply_insertions(raw,edits,codec)
        output['diff'] = ''.join(difflib.unified_diff(
            raw.decode(codec).removeprefix('\ufeff').splitlines(keepends=True),
            after.decode(codec).removeprefix('\ufeff').splitlines(keepends=True),fromfile=relative,tofile=relative))
    return output
