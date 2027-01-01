"""Bounded explicit-new designer inventory from evaluated Python/CLI type evidence.

Read only. Never performs or authorizes a designer move. The existing Roslyn
index-backed scan remains the default.
"""
import hashlib
import json
from pathlib import Path
import subprocess

from csharp_external_catalog import external_member_catalog
from csharp_assembly_types import assembly_types
from csharp_index_evidence import verify_tracked_source
from csharp_receiver_binding import local_names, static_scope
from csharp_syntax import source_position
from csharp_syntax_index import build_index
from project_evidence import msbuild_evidence

CONTROL = 'System.Windows.Forms.Control'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ordinary_type(name):
    return bool(name and not name.startswith('file:') and not any(c in name for c in ('+', '<', '!', '~', '?', '[', chr(96))))


def nodes(root):
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.named_children))


def python_designer_inventory(project, evaluated, file=None):
    project, evaluated = Path(project).resolve(), Path(evaluated).resolve()
    root = project.parent
    evidence = msbuild_evidence(evaluated, project)
    raw_evidence = evaluated.read_bytes()
    project_hash, evidence_hash = digest(project),hashlib.sha256(raw_evidence).hexdigest()
    if evidence['sha256'] != evidence_hash:
        raise ValueError('MSBuild evidence changed before inventory.')
    # The general project evidence view intentionally drops some metadata;
    # use these exact same verified raw bytes to retain EmbedInteropTypes.
    refs = json.loads(raw_evidence)['Items'].get('ReferencePath')
    if not isinstance(refs,list) or not refs or 'DefineConstants' not in evidence['properties'] or 'Compile' not in evidence['items']:
        raise ValueError('Evaluated Compile, DefineConstants and compiler ReferencePath are required.')
    # Keep every globally visible embedded reference in both inventories,
    # but its types are blockers only, never positive ancestry endpoints.
    paths, embedded_paths = set(),set()
    for row in refs:
        embed=str(row.get('EmbedInteropTypes','')).lower()
        if row.get('Aliases','') not in ('','global') or embed not in ('','false','true'):
            raise ValueError('Aliased or invalid compiler reference metadata is unsupported.')
        path=str((root / row['Identity']).resolve())
        if row.get('FullPath') and str((root / row['FullPath']).resolve())!=path:
            raise ValueError('Conflicting evaluated reference path.')
        paths.add(path)
        if embed=='true':
            embedded_paths.add(path)
    embedded_types,embedded_hashes=set(),{}
    for path in embedded_paths:
        data=Path(path).read_bytes()
        embedded_types.update(assembly_types(data))
        embedded_hashes[path]=hashlib.sha256(data).hexdigest()
    # Exact TypeDef/AssemblyRef ancestry, not just a full-name parent chain.
    # The existing metadata catalog's hierarchy is independent of Roslyn.
    hierarchy_catalog = external_member_catalog(refs, project, {CONTROL:['Controls']},
                                                inheritance_names=['Controls'])
    hierarchy = hierarchy_catalog['Hierarchy']
    reference_identity = {(r['AssemblyIdentity'],r['ModuleMvid'],r['DefiningReference']['Sha256'])
                          for r in hierarchy_catalog['References'] if not r['DefiningReference']['EmbedInteropTypes']}
    hierarchy_hashes = sorted(r['DefiningReference']['Sha256'] for r in hierarchy_catalog['References'])

    selected = None
    if file is not None:
        path = (root / file).resolve()
        if not path.is_relative_to(root):
            raise ValueError('File is outside the project root.')
        selected = path.relative_to(root).as_posix()

    def collect(project, evaluated, catalog, declarations, binding, projections, parsed_model, reference_hashes, commit, dirty):
        if (set(reference_hashes) != paths or sorted(reference_hashes.values()) != hierarchy_hashes or
                any(reference_hashes.get(name)!=value for name,value in embedded_hashes.items())):
            raise ValueError('Compiler reference inputs differ between metadata passes.')
        files = {entry['file']:entry for entry in catalog['files']}
        if selected and selected not in files:
            raise ValueError('File is not in the evaluated Compile items.')
        source_types = set(binding.types)
        external_owners = hierarchy['Owners']
        blocked = set(hierarchy['BlockedOwners']) | set(hierarchy['ForwardedOwners']) | embedded_types
        # Roslyn uses the exact compilation Control type. A source-only
        # synthetic Control is supported; mixed duplicate identity abstains.
        source_control = CONTROL in source_types
        control_row = external_owners.get(CONTROL,{})
        external_control = (CONTROL not in blocked and
                            (control_row.get('AssemblyIdentity'),control_row.get('ModuleMvid'),
                             control_row.get('ReferenceSha256')) in reference_identity)
        control_kind = ('source' if source_control and not external_control and CONTROL not in blocked
                        else 'external' if external_control and not source_control else None)
        cache = {}

        def external_state(name):
            current, seen, previous = name, set(), None
            while current and current not in seen and len(seen)<64:
                if current in source_types or current in embedded_types or not ordinary_type(current):
                    return None
                row = external_owners.get(current)
                info = binding.external_types.get(current)
                # Nonclass types cannot derive from Control. Do not treat a
                # forwarded/multiply defined name as an identified type.
                if (info and info[0] in ('struct','enum','interface') and
                        current not in hierarchy['ForwardedOwners'] and previous is None):
                    return False
                if current in blocked or not row or not info or info[0] != 'class':
                    return None
                identity = row['AssemblyIdentity'],row['ModuleMvid'],row['ReferenceSha256']
                if identity not in reference_identity:
                    return None
                if previous:
                    edge, prior = previous
                    if edge['AssemblyIdentity'] != identity[0] or edge['SameModule'] and identity != prior:
                        return None
                if current == CONTROL:
                    return control_kind == 'external' if control_kind else None
                if current == 'System.Object':
                    return False if row['Base'] is None else None
                seen.add(current)
                edge = row['Base']
                if not isinstance(edge,dict):
                    return None
                previous,current = (edge,identity),edge['MetadataOwner']
            return None

        def source_state(name):
            current,seen = name,set()
            while current and current not in seen and len(seen)<64:
                if not ordinary_type(current) or current in binding.external_types or current in blocked:
                    return None
                if current not in binding.classes:
                    return False if binding.kinds.get(current) in ('struct','enum','interface') else None
                if current in binding.incomplete_type_bases or binding.type_parameters.get(current):
                    return None
                if current == CONTROL:
                    return control_kind == 'source' if control_kind else None
                if current not in binding.base_types:
                    return False
                ref = binding.bases.get(current)
                if not ref:
                    return None
                if ref[1] == '#object':
                    return False
                if ref[1].startswith('external::'):
                    return external_state(ref[1][10:])
                seen.add(current)
                current = binding.resolve(ref,base=True)
            return None

        def state(kind,name):
            key = kind,name
            if key not in cache:
                cache[key] = source_state(name) if kind=='source' else external_state(name)
            return cache[key]

        def exact_created(kind,owner,context,raw,codec,aliases):
            if kind is None:
                return None
            if kind.type == 'predefined_type':
                return 'primitive',raw[kind.start_byte:kind.end_byte].decode(codec)
            if kind.type not in ('identifier','qualified_name','alias_qualified_name'):
                return None
            reference = binding.reference(kind,owner,context,raw,codec,aliases)
            value = binding.value_type(kind,raw,codec,owner,context,aliases)
            if not reference or not value:
                return None
            if value.startswith('@external::'):
                name = value[11:]
                return ('external',name) if ordinary_type(name) and name not in source_types else None
            if value.startswith('@global::'):
                name = binding.resolve(reference)
                return ('source',name) if ordinary_type(name) and name in source_types else None
            return None

        controls,unresolved = [],[]
        for relative,entry in sorted(files.items()):
            if selected and relative!=selected:
                continue
            path = root / relative
            original = path.read_bytes()
            if hashlib.sha256(original).hexdigest()!=entry['sha256']:
                raise ValueError('Source changed during inventory: '+relative)
            projected = projections[relative]
            codec,tree = parsed_model(relative,projected)
            aliases = binding.aliases(tree,projected,codec)
            verified = False
            def text(node):
                return projected[node.start_byte:node.end_byte].decode(codec) if node else ''
            for node in nodes(tree.root_node):
                if node.type not in ('object_creation_expression','implicit_object_creation_expression'):
                    continue
                declaration,method,constructor,parent = None,None,None,node.parent
                while parent:
                    if parent.type=='method_declaration' and method is None:
                        method=parent
                    if parent.type=='constructor_declaration' and constructor is None:
                        constructor=parent
                    if parent.type=='class_declaration':
                        declaration=parent
                        break
                    parent=parent.parent
                if not declaration:
                    continue
                if method and text(method.child_by_field_name('name')).removeprefix('@')=='InitializeComponent':
                    params=method.child_by_field_name('parameters')
                    if params and not [p for p in params.named_children if p.type!='comment']:
                        continue
                ident=declaration.child_by_field_name('name')
                owner=declarations.get((relative,ident.start_byte)) if ident else None
                line=source_position(original,node,codec,relative)['line']
                owner_state=state('source',owner)
                if owner_state is False:
                    continue
                def unknown(reason,created=None):
                    unresolved.append({'file':relative,'line':line,'reason':reason,
                                       **({'type':created} if created else {})})
                if owner_state is not True:
                    unknown('owner_hierarchy_unknown')
                    continue
                if entry['preprocessor_present']:
                    unknown('conditional_source')
                    continue
                if not verified:
                    verify_tracked_source(root,relative,original)
                    verified=True
                if node.type!='object_creation_expression':
                    unknown('target_typed_creation_unsupported')
                    continue
                created=exact_created(node.child_by_field_name('type'),owner,node,projected,codec,aliases)
                if not created:
                    unknown('creation_type_unknown')
                    continue
                if created[0]=='primitive':
                    continue
                created_state=state(*created)
                if created_state is False:
                    continue
                if created_state is None:
                    unknown('creation_hierarchy_unknown',created[1])
                    continue
                target,review='', 'Review creation and ownership'
                parent=node.parent
                if parent and parent.type=='assignment_expression' and parent.child_by_field_name('right')==node:
                    left=parent.child_by_field_name('left')
                    target=text(left)
                    name=left if left.type=='identifier' else (
                        left.child_by_field_name('name') if left.type=='member_access_expression' and
                        text(left.child_by_field_name('expression'))=='this' else None)
                    # Only exact own directly declared field; any lexical
                    # blocker or unknown scope retains the conservative review.
                    scope=method or constructor
                    current = parent
                    ordinary_scope = True
                    while current and current != scope:
                        if current.type in ('lambda_expression','anonymous_method_expression','local_function_statement','query_expression'):
                            ordinary_scope=False
                            break
                        current=current.parent
                    if (name and scope and ordinary_scope and current==scope and
                            not static_scope(scope,projected,codec)):
                        spelling=text(name).removeprefix('@')
                        body=declaration.child_by_field_name('body')
                        fields=[n for d in body.named_children if d.type=='field_declaration'
                                for v in d.named_children if v.type=='variable_declaration'
                                for n in v.named_children if n.type=='variable_declarator' and
                                text(n.child_by_field_name('name')).removeprefix('@')==spelling] if body else []
                        names=local_names(scope,projected,codec)
                        if len(fields)==1 and names is not None and (left.type!='identifier' or spelling not in names):
                            review='Review with designer-move'
                elif parent and parent.type=='variable_declarator':
                    target=text(parent.child_by_field_name('name'))
                    review='Review local lifetime and uses'
                member=text((method or constructor).child_by_field_name('name')) if method or constructor else 'initializer'
                controls.append({'Class':owner,'File':relative,'Line':line,'Type':created[1],
                                 'Target':target,'Member':member,'Location':'DesignerOutsideInitializeComponent'
                                 if relative.lower().endswith('.designer.cs') else 'Code','Review':review})
        # Check all evaluated source and compiler reference input hashes
        # again; no cached/indexed result or unverified compilation is used.
        if (digest(project)!=project_hash or digest(evaluated)!=evidence_hash or
                subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip()!=commit or
                any(digest(root/name)!=entry['sha256'] for name,entry in files.items()) or
                any(digest(Path(name))!=value for name,value in reference_hashes.items())):
            raise ValueError('Compiler input changed during designer inventory.')
        return {'semantic':False,'evidence':'Python evaluated source and exact CLR class ancestry',
                'controls':controls,'unresolved':unresolved,'issues':[],'writes_source':False,
                'compiler_validation_required':True,'evaluated_inputs_only':True,'input_manifest':{
                    'project_sha256':project_hash,'evaluated_sha256':evidence_hash,'source_commit':commit,
                    'sources':{name:entry['sha256'] for name,entry in files.items()},
                    'references':reference_hashes,'define_constants':catalog['configuration']['define_constants']}}

    return build_index(project,evaluated,designer_inventory=collect)
