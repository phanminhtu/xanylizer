"""Opt-in exact external usage sidecar; no default source V2 publication.

Targets are the complete supported requested declaration universe, independent
of observed usage. A zero result is zero *proved* positions, never a claim that
the compiler has no usages outside the bounded binder coverage.
"""
import codecs
import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import time
import uuid

from csharp_external_catalog import OWNER, MEMBER, external_member_catalog
from project_evidence import msbuild_evidence

FORMAT = 'ExternalMemberUsage/v1'
COVERAGE = 'bounded_explicit_proof'
OPS = {'Invocation', 'Read', 'Write', 'ReadWrite'}
HASH = re.compile(r'[0-9a-f]{64}\Z')
COMMIT = re.compile(r'[0-9a-f]{40}\Z')
INTRINSICS = frozenset('System.Void System.Boolean System.Char System.SByte System.Byte System.Int16 System.UInt16 System.Int32 System.UInt32 System.Int64 System.UInt64 System.Single System.Double System.String System.Object System.IntPtr System.UIntPtr'.split())


def _hash(value):
    return isinstance(value,str) and bool(HASH.fullmatch(value))


def _identifier(value, pattern):
    return isinstance(value,str) and bool(pattern.fullmatch(value))


def _mvid(value):
    try:
        return isinstance(value,str) and str(uuid.UUID(value)) == value and uuid.UUID(value).int != 0
    except (ValueError, AttributeError, TypeError):
        return False


def _token(value, tag):
    return type(value) is int and 0 < value <= 0xffffffff and value >> 24 == tag and value & 0xffffff != 0


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _file(value):
    if not isinstance(value,str) or not value or '\\' in value or ':' in value:
        raise ValueError('Expected normalized project-relative file.')
    p=PurePosixPath(value)
    if p.is_absolute() or '..' in p.parts or str(p)!=value or str(p)=='.':
        raise ValueError('Invalid project-relative file.')
    return value


def _basename(value):
    return _file(value) if '/' not in value else None


def _reference(ref):
    if not isinstance(ref,dict):
        raise ValueError('Invalid defining reference.')
    f=ref.get('FileName')
    aliases=ref.get('Aliases')
    if (not isinstance(f,str) or not _basename(f) or not _hash(ref.get('Sha256')) or
            not isinstance(aliases,list) or not aliases or any(not isinstance(x,str) or not x for x in aliases) or
            aliases!=sorted(set(aliases)) or type(ref.get('EmbedInteropTypes')) is not bool):
        raise ValueError('Invalid exact defining reference.')
    return f,ref['Sha256'],tuple(aliases),ref['EmbedInteropTypes']


def identity(row):
    """Stable exact join key; no name, doc ID or signature-only fallback."""
    if not isinstance(row,dict):
        raise ValueError('Catalog target must be an object.')
    ref=row.get('DefiningReference')
    _reference(ref)
    kind=row.get('Kind')
    if (kind not in ('Method','Property') or row.get('Attribution')!='exact' or
            not _mvid(row.get('ModuleMvid')) or not _token(row.get('MetadataToken'), 0x06 if kind=='Method' else 0x17) or
            not _identifier(row.get('MetadataOwner'),OWNER) or not _identifier(row.get('MetadataName'),MEMBER) or
            not isinstance(row.get('AssemblyIdentity'),str) or not row['AssemblyIdentity'] or
            ref['EmbedInteropTypes'] or 'global' not in ref['Aliases']):
        raise ValueError('Invalid exact external member identity.')
    return ref['Sha256'],row['ModuleMvid'],row['MetadataToken'],kind,row['MetadataOwner']


def _catalog_reference_key(row):
    if (not isinstance(row,dict) or not _mvid(row.get('ModuleMvid')) or
            not isinstance(row.get('AssemblyIdentity'),str) or not row['AssemblyIdentity']):
        raise ValueError('Invalid catalog reference identity.')
    return _reference(row.get('DefiningReference')),row['ModuleMvid'],row['AssemblyIdentity']


def _validate_forwarding(row,refs):
    if 'ForwardedVia' not in row and 'ForwardingChains' not in row:
        return
    via,chains=row.get('ForwardedVia'),row.get('ForwardingChains')
    if (not isinstance(via,list) or not via or any(not isinstance(v,str) or not v for v in via) or
            via!=sorted(set(via)) or not isinstance(chains,list) or not chains):
        raise ValueError('Invalid exact forwarding proof.')
    endpoint=_catalog_reference_key(row)
    observed,origins=set(),set()
    for chain in chains:
        if not isinstance(chain,list) or not 2<=len(chain)<=64:
            raise ValueError('Unsupported forwarding chain length.')
        keys=[_catalog_reference_key(reference) for reference in chain]
        # Each path has one concrete endpoint and unique ordinary global
        # physical references; no interop, aliased scope or cyclic identity.
        if (keys[-1]!=endpoint or len(set(keys))!=len(keys) or
                len({key[2] for key in keys})!=len(keys) or any(key not in refs for key in keys) or
                any(key[0][2]!=('global',) or key[0][3] for key in keys) or keys[0] in origins):
            raise ValueError('Forwarding chain does not match exact catalog references.')
        origins.add(keys[0])
        observed.update(key[2] for key in keys[:-1])
    if sorted(observed)!=via:
        raise ValueError('Forwarded origin inventory differs from exact chains.')


def _validate_type_identity(row,refs):
    value=row.get('ReturnTypeIdentity')
    if value is None:
        return
    if (row.get('Kind')!='Property' or row.get('ReturnType') in INTRINSICS or
            not isinstance(value,dict) or value.get('Attribution')!='exact' or
            not _identifier(value.get('MetadataOwner'),OWNER) or value['MetadataOwner']!=row['ReturnType'] or
            not _token(value.get('MetadataToken'),0x02) or value.get('TypeKind') not in (
                'class','interface','struct','enum') or
            _catalog_reference_key(value) not in refs or value['DefiningReference']['EmbedInteropTypes'] or
            'global' not in value['DefiningReference']['Aliases']):
        raise ValueError('Invalid exact nominal return type identity.')
    _validate_forwarding(value,refs)


def _member(row):
    key=identity(row)
    types=row.get('ParameterTypes')
    result=row.get('ReturnType')
    supported = INTRINSICS
    if 'SelfTypeToken' in row or 'SelfTypeKind' in row:
        owner = row['MetadataOwner']
        if (row['Kind'] != 'Method' or row['MetadataName']=='.ctor' or type(row.get('IsStatic')) is not bool or owner in INTRINSICS or
                row['IsStatic'] is False and result == owner or
                not _token(row.get('SelfTypeToken'), 0x02) or row.get('SelfTypeKind') not in ('class', 'struct') or
                not isinstance(types, list) or owner not in [result, *types]):
            raise ValueError('Invalid exact same-owner signature identity.')
        supported = supported | {owner}
    method=row['Kind']=='Method'
    constructor=row['MetadataName']=='.ctor'
    indexer=row.get('Indexer') is True
    if (not isinstance(types,list) or any(not isinstance(t,str) or t=='System.Void' for t in types) or
            not isinstance(result,str) or type(row.get('IsStatic')) is not bool):
        raise ValueError('Unsupported catalog signature.')
    if constructor:
        nominal=row.get('NominalParameters')
        if ('Indexer' in row or not method or row.get('Constructor') is not True or row['IsStatic'] or result!='System.Void' or
                not isinstance(nominal,list) or any(type(i) is not int or not 0<=i<len(types) for i in nominal) or
                nominal!=[i for i,t in enumerate(types) if t not in INTRINSICS] or
                any(not _identifier(types[i],OWNER) for i in nominal) or
                type(row.get('RequiredParameters')) is not bool or 'ReturnTypeIdentity' in row):
            raise ValueError('Invalid exact constructor declaration.')
    elif indexer:
        nominal=row.get('NominalParameters')
        if (method or 'Constructor' in row or row['IsStatic'] or not types or
                row.get('RequiredParameters') is not True or not isinstance(nominal,list) or
                any(type(i) is not int or not 0<=i<len(types) for i in nominal) or
                nominal!=[i for i,t in enumerate(types) if t not in INTRINSICS] or
                any(not _identifier(types[i],OWNER) for i in nominal) or
                result not in INTRINSICS and (not _identifier(result,OWNER) or
                                              not isinstance(row.get('ReturnTypeIdentity'),dict))):
            raise ValueError('Invalid exact indexer declaration.')
    elif ('Indexer' in row or 'Constructor' in row or 'NominalParameters' in row or any(t not in supported for t in types) or
            result not in supported and (method or not _identifier(result,OWNER) or
                                          not isinstance(row.get('ReturnTypeIdentity'),dict))):
        raise ValueError('Unsupported ordinary catalog signature.')
    doc=('M:' if method else 'P:')+row['MetadataOwner']+('.#ctor' if constructor else '.'+row['MetadataName'])
    if types:
        doc+='('+','.join(types)+')'
    if row.get('DocumentationId')!=doc:
        raise ValueError('Catalog documentation identity differs from exact signature.')
    if not method:
        setter=row.get('SetterMetadataToken')
        if (types and not indexer or result=='System.Void' or 'SetterMetadataToken' not in row or 'SetterIsPublic' not in row or
                not _token(row.get('GetterMetadataToken'),0x06) or
                setter is not None and not _token(setter,0x06) or
                (setter is None and row.get('SetterIsPublic') is not None or
                 setter is not None and type(row.get('SetterIsPublic')) is not bool) or
                setter==row['GetterMetadataToken']):
            raise ValueError('Invalid property accessor proof.')
    if 'RequiredParameters' in row and type(row['RequiredParameters']) is not bool:
        raise ValueError('Invalid parameter applicability proof.')
    return key


def validate_catalog(catalog):
    if (not isinstance(catalog,dict) or catalog.get('Format')!='ExternalMemberCatalog/v1' or
            any(not isinstance(catalog.get(k),list) for k in ('References','Members','Unresolved'))):
        raise ValueError('Expected ExternalMemberCatalog/v1.')
    if 'Indexers' in catalog and catalog['Indexers'] is not True:
        raise ValueError('Indexer catalog mode must be explicitly true.')
    refs=set()
    for row in catalog['References']:
        if (not isinstance(row,dict) or not _mvid(row.get('ModuleMvid')) or
                not isinstance(row.get('AssemblyIdentity'),str) or not row['AssemblyIdentity']):
            raise ValueError('Invalid catalog reference.')
        reference=_reference(row.get('DefiningReference'))
        if 'global' not in reference[2]:
            raise ValueError('Catalog cannot contain alias-only references.')
        key=reference,row['ModuleMvid'],row['AssemblyIdentity']
        if key in refs:
            raise ValueError('Duplicate catalog reference.')
        refs.add(key)
    if not refs:
        raise ValueError('Empty catalog reference universe.')
    keys=set()
    tokens=set()
    groups={}
    for row in catalog['Members']:
        key=_member(row)
        if row.get('Indexer') is True and catalog.get('Indexers') is not True:
            raise ValueError('Indexer declaration requires opt-in catalog mode.')
        if (_reference(row['DefiningReference']),row['ModuleMvid'],row['AssemblyIdentity']) not in refs:
            raise ValueError('Target does not match a catalog reference.')
        _validate_forwarding(row,refs)
        _validate_type_identity(row,refs)
        if key in keys or key[:4] in tokens:
            raise ValueError('Duplicate or ambiguous catalog target.')
        keys.add(key)
        tokens.add(key[:4])
        group=(row['MetadataOwner'],row['MetadataName'])
        groups.setdefault(group,[]).append(row)
    unresolved={}
    for row in catalog['Unresolved']:
        if (not isinstance(row,dict) or not _identifier(row.get('MetadataOwner'),OWNER) or
                not _identifier(row.get('MetadataName'),MEMBER) or
                not isinstance(row.get('Reason'),str) or not row['Reason']):
            raise ValueError('Invalid unresolved group.')
        group=(row['MetadataOwner'],row['MetadataName'])
        g=groups.get(group)
        if g or group in unresolved:
            raise ValueError('Conflicting resolved/unresolved group.')
        unresolved[group]=row['Reason']
    if 'Hierarchy' in catalog:
        h=catalog['Hierarchy']
        if (not isinstance(h,dict) or h.get('Format')!='ExternalClassHierarchy/v1' or
                any(not isinstance(h.get(k),list) or any(not isinstance(x,str) or not x for x in h[k]) or
                    h[k]!=sorted(set(h[k])) for k in ('Names','BlockedOwners','ForwardedOwners')) or
                any(not _identifier(name,MEMBER) or name=='.ctor' for name in h['Names']) or
                not isinstance(h.get('Owners'),dict)):
            raise ValueError('Invalid exact class hierarchy inventory.')
        ref_keys={(key[2],key[1],key[0][1]) for key in refs}
        blocked=set(h['BlockedOwners']) | set(h['ForwardedOwners'])
        for owner,value in h['Owners'].items():
            if (not _identifier(owner,OWNER) or owner in blocked or not isinstance(value,dict) or
                    (value.get('AssemblyIdentity'),value.get('ModuleMvid'),value.get('ReferenceSha256')) not in ref_keys or
                    not isinstance(value.get('DeclaredNames'),list) or
                    any(not isinstance(name,str) or name not in h['Names'] for name in value['DeclaredNames']) or
                    value['DeclaredNames']!=sorted(set(value['DeclaredNames']))):
                raise ValueError('Hierarchy owner is not a proved reference declaration.')
            base=value.get('Base')
            if base is not None and (not isinstance(base,dict) or not _identifier(base.get('MetadataOwner'),OWNER) or
                                     not isinstance(base.get('AssemblyIdentity'),str) or not base['AssemblyIdentity'] or
                                     type(base.get('SameModule')) is not bool):
                raise ValueError('Invalid declared base identity.')
    if not groups and not unresolved:
        raise ValueError('Catalog has no requested groups.')
    return groups,unresolved


class ExternalUsageCollector:
    def __init__(self,catalog,evidence=None,*,_owned_catalog=False):
        # The private query loader owns a newly parsed JSON object exclusively.
        # All public collector callers retain defensive catalog copying.
        self.catalog=catalog if _owned_catalog else copy.deepcopy(catalog)
        groups,self.unresolved=validate_catalog(self.catalog)
        self._groups={k:tuple(v) for k,v in groups.items()}
        self._names={kind:{row['MetadataName'] for row in self.catalog['Members'] if row['Kind']==kind and
                           row['MetadataName']!='.ctor' and row.get('Indexer') is not True} for kind in ('Method','Property')}
        self._names['Constructor']={row['MetadataName'] for row in self.catalog['Members']
                                    if row.get('Constructor') is True}
        self._names['Indexer']={row['MetadataName'] for row in self.catalog['Members']
                                if row.get('Indexer') is True}
        self._hierarchy=None
        if 'Hierarchy' in self.catalog:
            from csharp_external_inherited import ExternalPropertyHierarchy
            self._hierarchy=ExternalPropertyHierarchy(self.catalog)
        self._targets=tuple(self.catalog['Members'])
        self._ids={identity(row):i for i,row in enumerate(self._targets)}
        self._edges=set()
        self._coordinates={}
        self._evidence=evidence
        self.timings={}
        self._clock=time.monotonic()

    def stage(self,name):
        now=time.monotonic()
        self.timings[name]=round(now-self._clock,3)
        self._clock=now

    def members(self,owner,name,kind=None):
        rows=self._groups.get((owner,name),())
        return tuple(copy.deepcopy(row) for row in rows if kind is None or row['Kind']==kind)

    def inherited_property(self,owner,name,source_types=()):
        row=self._hierarchy.property(owner,name,source_types) if self._hierarchy is not None else None
        return copy.deepcopy(row) if row is not None else None

    def inherited_method_group(self,owner,name,source_types=()):
        rows = self._hierarchy.method_group(owner,name,source_types) if self._hierarchy is not None else None
        return copy.deepcopy(rows) if rows is not None else None

    def requested(self,name,kind):
        return name in self._names.get(kind,())

    def add(self,row,file,line,column,operation):
        target=self._ids.get(identity(row))
        if target is None or row!=self._targets[target]:
            raise ValueError('Usage is not an exact catalog member row.')
        _file(file)
        self._record_target(target,file,line,column,operation)

    def _record_target(self,target,file,line,column,operation):
        # Internal path only: exact target index and normalized file are
        # already validated by the caller. Operation and coordinates are
        # still checked identically to catalog-row insertion.
        row=self._targets[target]
        if type(line) is not int or type(column) is not int or min(line,column)<1:
            raise ValueError('Invalid usage coordinate.')
        constructor=row.get('Constructor') is True
        expected=(operation=='Read' and row.get('RequiredParameters') is True and row.get('NominalParameters')==[]
                  if constructor else operation=='Invocation' if row['Kind']=='Method'
                  else operation in ('Read','Write','ReadWrite'))
        if row.get('Indexer') is True and (self.catalog.get('Indexers') is not True or
                row['MetadataName']!='Item' or row['NominalParameters']):
            raise ValueError('Unsupported indexer usage proof.')
        if (operation not in OPS or not expected or
                operation in ('Write','ReadWrite') and not row.get('SetterIsPublic')):
            raise ValueError('Incompatible usage operation.')
        coordinate=(file,line,column)
        record=(operation,target)
        if coordinate in self._coordinates and self._coordinates[coordinate]!=record:
            raise ValueError('Conflicting external bindings at one source anchor.')
        self._coordinates[coordinate]=record
        self._edges.add((file,line,column,operation,target))

    def observe(self,node,method,owner,raw,projected,codec,bindings,aliases,file,name,kind):
        from csharp_syntax import source_position
        if kind=='Constructor':
            from csharp_external_constructor_binding import bind_external_constructor
            selected=bind_external_constructor(node,method,owner,projected,codec,bindings,aliases,self)
            row,anchor=selected if selected else (None,None)
            operation='Read'
            if row is not None and (anchor!=name or anchor.type!='new'):
                raise ValueError('Constructor proof changed the exact new-keyword anchor.')
        elif kind=='Indexer':
            from csharp_external_indexer_binding import bind_external_indexer
            selected=bind_external_indexer(node,method,owner,projected,codec,bindings,aliases,self)
            row,operation,anchor=selected if selected else (None,None,None)
            if row is not None and (anchor!=name or anchor!=node or anchor.type!='element_access_expression'):
                raise ValueError('Indexer proof changed the exact receiver anchor.')
        elif kind=='Method':
            from csharp_external_method_binding import bind_external_invocation
            row=bind_external_invocation(node,method,owner,projected,codec,bindings,aliases,self)
            operation='Invocation'
        else:
            from csharp_external_property_binding import bind_external_property
            selected=bind_external_property(node,method,owner,projected,codec,bindings,aliases,self)
            row,operation=selected if selected else (None,None)
        if row is not None:
            at=source_position(raw,name,codec,file)
            self.add(row,file,at['line'],at['column'],operation)

    def finish(self,project,evaluated,sources,reference_hashes,commit,fingerprint,dirty,symbols):
        if self._evidence is None:
            raise ValueError('Explicit evaluated usage evidence is required.')
        e=self._evidence
        if (dirty or commit!=e['SourceCommit'] or fingerprint!=e['SourceFingerprint'] or project.name!=e['Project'] or
                _digest(Path(evaluated).read_bytes())!=e['EvidenceSha256'] or
                sources!=e['_raw_sources'] or reference_hashes!=e['_global_refs'] or
                set(symbols)!=set(e['DefineConstants'])):
            raise ValueError('Source/reference/evaluated binding evidence changed.')
        current=prepare_inputs(project,evaluated)
        if current!=e:
            raise ValueError('Compiler inputs changed during external usage collection.')
        report={k:v for k,v in e.items() if not k.startswith('_')}
        report.update(Format=FORMAT,Coverage=COVERAGE,Catalog=copy.deepcopy(self.catalog),
                      Targets=copy.deepcopy(list(self._targets)),
                      Positions=[{'File':f,'Line':l,'Column':c,'Operation':op,'TargetId':target}
                                 for f,l,c,op,target in sorted(self._edges)])
        validate_sidecar(report)
        self.stage('final_input_recheck')
        return report


def prepare_inputs(project,evaluated):
    """Pin independent physical compiler inputs, including alias-only refs."""
    from csharp_preprocessor import symbol_names
    project=Path(project).resolve()
    root=project.parent
    e=msbuild_evidence(evaluated,project)
    if not all(k in e['items'] for k in ('Compile','ReferencePath')) or not e['items']['ReferencePath']:
        raise ValueError('Evaluated Compile and ReferencePath evidence required.')
    data=json.loads(Path(evaluated).read_bytes())
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.PIPE).decode('utf8').replace('\r\n','\n').strip()
    if any(row and (row[0].islower() or row[0]=='S') for row in git('ls-files','-v','--','.').splitlines()):
        raise ValueError('Hidden Git worktree flags prevent exact source evidence.')
    if git('status','--porcelain','--untracked-files=normal','--','.',
           ':(exclude,glob)**/analysis-out/**',':(exclude)AGENTS.md'):
        raise ValueError('Clean source checkout required.')
    commit=git('rev-parse','HEAD')
    tree='\n'.join(line for line in git('-c','core.quotePath=true','ls-tree','-r','HEAD','--','.').split('\n')
                   if not line.split('\t')[-1].strip('"').startswith('analysis-out/')
                   and line.split('\t')[-1].strip('"')!='AGENTS.md')
    raw_sources={}
    inputs=[]
    for row in data['Items']['Compile']:
        path=(root/row['Identity']).resolve()
        if row.get('FullPath') and Path(row['FullPath']).resolve()!=path or not path.is_relative_to(root):
            raise ValueError('Conflicting evaluated source path.')
        relative=path.relative_to(root).as_posix()
        _file(relative)
        if relative in raw_sources:
            raise ValueError('Duplicate evaluated source.')
        raw=path.read_bytes()
        if raw.startswith((codecs.BOM_UTF32_LE,codecs.BOM_UTF32_BE)):
            raise ValueError('Unsupported compiler source encoding.')
        codec='utf-16' if raw.startswith((codecs.BOM_UTF16_LE,codecs.BOM_UTF16_BE)) else 'utf-8-sig'
        raw_sources[relative]=_digest(raw)
        inputs.append('S:'+relative+':'+_digest(raw.decode(codec).encode('utf8')))
    reference_inputs={}
    global_refs={}
    for row in data['Items']['ReferencePath']:
        path=(root/row['Identity']).resolve()
        if row.get('FullPath') and Path(row['FullPath']).resolve()!=path:
            raise ValueError('Conflicting evaluated reference path.')
        aliases=row.get('Aliases','') or ''
        embed=row.get('EmbedInteropTypes','') or ''
        if not isinstance(aliases,str) or str(embed).lower() not in ('','true','false'):
            raise ValueError('Unsupported reference metadata.')
        aliases=sorted({x.strip() for x in aliases.split(',') if x.strip()} or {'global'})
        reference={'FileName':path.name,'Sha256':_digest(path.read_bytes()),
                   'Aliases':aliases,'EmbedInteropTypes':str(embed).lower()=='true'}
        key=str(path)
        if key in reference_inputs and reference_inputs[key]!=reference:
            raise ValueError('Conflicting evaluated reference metadata.')
        reference_inputs[key]=reference
        if 'global' in aliases:
            global_refs[key]=reference['Sha256']
    for value in reference_inputs.values():
        inputs.append('R:'+value['FileName']+':'+value['Sha256'].upper())
    symbols=sorted(symbol_names(e['properties']['DefineConstants']))
    return {'SourceCommit':commit,'SourceFingerprint':_digest(tree.encode()),
            'Project':project.name,'CompilationFingerprint':_digest('\n'.join(sorted(inputs,key=lambda x:x.encode('utf-16-be'))).encode()),
            'EvidenceSha256':e['sha256'],'DefineConstants':symbols,
            'ReferenceInputs':sorted(reference_inputs.values(),key=lambda r:(r['FileName'],r['Sha256'],r['Aliases'],r['EmbedInteropTypes'])),
            'SourceFiles':sorted(raw_sources),'_raw_sources':raw_sources,'_global_refs':global_refs}


def collector_from_evidence(project,evaluated,requests,inheritance_names=(),nominal_properties=False,resolve_forwarders=False,indexers=False):
    started=time.monotonic()
    e=prepare_inputs(project,evaluated)
    pinned=time.monotonic()
    data=json.loads(Path(evaluated).read_bytes())
    catalog=external_member_catalog(data['Items']['ReferencePath'],project,requests,
                                    inheritance_names=inheritance_names,nominal_properties=nominal_properties,
                                    resolve_forwarders=resolve_forwarders,indexers=indexers)
    expected=sorted(_reference(row) for row in e['ReferenceInputs'] if 'global' in row['Aliases'])
    observed=sorted(_reference(row['DefiningReference']) for row in catalog['References'])
    if expected!=observed:
        raise ValueError('Catalog reference bytes or metadata differ from evaluated inputs.')
    collector=ExternalUsageCollector(catalog,e)
    collector.timings.update(input_pin=round(pinned-started,3),catalog=round(time.monotonic()-pinned,3))
    return collector


def validate_sidecar(data):
    return _validate_sidecar(data)


def _validate_sidecar(data,*,_owned_catalog=False):
    if (not isinstance(data,dict) or data.get('Format')!=FORMAT or data.get('Coverage')!=COVERAGE or
            not isinstance(data.get('SourceCommit'),str) or not COMMIT.fullmatch(data['SourceCommit']) or
            any(not _hash(data.get(k)) for k in ('SourceFingerprint','CompilationFingerprint','EvidenceSha256')) or
            not isinstance(data.get('Project'),str) or not _basename(data['Project']) or
            not isinstance(data.get('Positions'),list) or not isinstance(data.get('SourceFiles'),list) or
            not isinstance(data.get('DefineConstants'),list) or any(not isinstance(x,str) for x in data['DefineConstants']) or
            data['DefineConstants']!=sorted(set(data['DefineConstants'])) or
            not isinstance(data.get('ReferenceInputs'),list)):
        raise ValueError('Invalid external usage sidecar.')
    collector=ExternalUsageCollector(data.get('Catalog'),_owned_catalog=_owned_catalog)
    if data.get('Targets')!=list(collector._targets):
        raise ValueError('Target list must equal complete catalog members.')
    inputs=[_reference(r) for r in data['ReferenceInputs']]
    expected=sorted(r for r in inputs if 'global' in r[2])
    observed=sorted(_reference(r['DefiningReference']) for r in collector.catalog['References'])
    if expected!=observed:
        raise ValueError('Sidecar catalog/physical reference evidence differs.')
    if any('global' not in r[2] for r in inputs) and any(
            'ForwardingChains' in row or 'ForwardingChains' in (row.get('ReturnTypeIdentity') or {})
            for row in collector.catalog['Members']):
        raise ValueError('Forwarded proof cannot use an alias-only compiler reference universe.')
    files={_file(f) for f in data['SourceFiles']}
    if len(files)!=len(data['SourceFiles']) or list(sorted(files))!=data['SourceFiles']:
        raise ValueError('Invalid source file inventory.')
    for row in data['Positions']:
        if not isinstance(row,dict) or set(row)!= {'File','Line','Column','Operation','TargetId'}:
            raise ValueError('Invalid usage row shape.')
        target=row['TargetId']
        if type(target) is not int or not 0<=target<len(collector._targets) or row['File'] not in files:
            raise ValueError('Unknown usage target or source file.')
        collector._record_target(target,row['File'],row['Line'],row['Column'],row['Operation'])
    if len(collector._edges)!=len(data['Positions']):
        raise ValueError('Duplicate external usage.')
    return collector


def query_usage(data,sha256,mvid,token,kind,owner):
    collector=validate_sidecar(data)
    if (not _hash(sha256) or not _mvid(mvid) or kind not in ('Method','Property') or
            not _token(token,0x06 if kind=='Method' else 0x17) or not _identifier(owner,OWNER)):
        raise ValueError('Full valid exact member identity required.')
    target=collector._ids.get((sha256,mvid,token,kind,owner))
    if target is None:
        return {'Status':'not_cataloged','Coverage':COVERAGE,'Target':None,'Positions':[]}
    positions=[r for r in data['Positions'] if r['TargetId']==target]
    return {'Status':'observed_matches' if positions else 'cataloged_zero_observed',
            'Coverage':COVERAGE,'Target':data['Targets'][target],'Positions':positions}


def query_group(data,owner,name):
    collector=validate_sidecar(data)
    if not _identifier(owner,OWNER) or not _identifier(name,MEMBER):
        raise ValueError('Exact requested owner/member group required.')
    rows=collector.members(owner,name)
    if rows:
        return {'Status':'cataloged','Coverage':COVERAGE,'Members':list(rows)}
    reason=collector.unresolved.get((owner,name))
    return {'Status':'unresolved_catalog_group' if reason else 'not_cataloged',
            'Coverage':COVERAGE,'Reason':reason,'Members':[]}
