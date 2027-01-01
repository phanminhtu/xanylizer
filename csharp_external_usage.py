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


def _member(row):
    key=identity(row)
    types=row.get('ParameterTypes')
    result=row.get('ReturnType')
    if (not isinstance(types,list) or any(not isinstance(t,str) or t not in INTRINSICS or t=='System.Void' for t in types) or
            not isinstance(result,str) or result not in INTRINSICS or type(row.get('IsStatic')) is not bool):
        raise ValueError('Unsupported catalog signature.')
    method=row['Kind']=='Method'
    doc=('M:' if method else 'P:')+row['MetadataOwner']+'.'+row['MetadataName']
    if types:
        doc+='('+','.join(types)+')'
    if row.get('DocumentationId')!=doc:
        raise ValueError('Catalog documentation identity differs from exact signature.')
    if not method:
        setter=row.get('SetterMetadataToken')
        if (types or result=='System.Void' or 'SetterMetadataToken' not in row or 'SetterIsPublic' not in row or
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
        if (_reference(row['DefiningReference']),row['ModuleMvid'],row['AssemblyIdentity']) not in refs:
            raise ValueError('Target does not match a catalog reference.')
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
    if not groups and not unresolved:
        raise ValueError('Catalog has no requested groups.')
    return groups,unresolved


class ExternalUsageCollector:
    def __init__(self,catalog,evidence=None):
        self.catalog=copy.deepcopy(catalog)
        groups,self.unresolved=validate_catalog(self.catalog)
        self._groups={k:tuple(v) for k,v in groups.items()}
        self._names={kind:{row['MetadataName'] for row in self.catalog['Members'] if row['Kind']==kind}
                     for kind in ('Method','Property')}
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

    def requested(self,name,kind):
        return name in self._names.get(kind,())

    def add(self,row,file,line,column,operation):
        target=self._ids.get(identity(row))
        if target is None or row!=self._targets[target]:
            raise ValueError('Usage is not an exact catalog member row.')
        if type(line) is not int or type(column) is not int or min(line,column)<1:
            raise ValueError('Invalid usage coordinate.')
        _file(file)
        if (operation not in OPS or
                (row['Kind']=='Method') != (operation=='Invocation') or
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
        if kind=='Method':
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


def collector_from_evidence(project,evaluated,requests):
    started=time.monotonic()
    e=prepare_inputs(project,evaluated)
    pinned=time.monotonic()
    data=json.loads(Path(evaluated).read_bytes())
    catalog=external_member_catalog(data['Items']['ReferencePath'],project,requests)
    expected=sorted(_reference(row) for row in e['ReferenceInputs'] if 'global' in row['Aliases'])
    observed=sorted(_reference(row['DefiningReference']) for row in catalog['References'])
    if expected!=observed:
        raise ValueError('Catalog reference bytes or metadata differ from evaluated inputs.')
    collector=ExternalUsageCollector(catalog,e)
    collector.timings.update(input_pin=round(pinned-started,3),catalog=round(time.monotonic()-pinned,3))
    return collector


def validate_sidecar(data):
    if (not isinstance(data,dict) or data.get('Format')!=FORMAT or data.get('Coverage')!=COVERAGE or
            not isinstance(data.get('SourceCommit'),str) or not COMMIT.fullmatch(data['SourceCommit']) or
            any(not _hash(data.get(k)) for k in ('SourceFingerprint','CompilationFingerprint','EvidenceSha256')) or
            not isinstance(data.get('Project'),str) or not _basename(data['Project']) or
            not isinstance(data.get('Positions'),list) or not isinstance(data.get('SourceFiles'),list) or
            not isinstance(data.get('DefineConstants'),list) or any(not isinstance(x,str) for x in data['DefineConstants']) or
            data['DefineConstants']!=sorted(set(data['DefineConstants'])) or
            not isinstance(data.get('ReferenceInputs'),list)):
        raise ValueError('Invalid external usage sidecar.')
    collector=ExternalUsageCollector(data.get('Catalog'))
    if data.get('Targets')!=list(collector._targets):
        raise ValueError('Target list must equal complete catalog members.')
    inputs=[_reference(r) for r in data['ReferenceInputs']]
    expected=sorted(r for r in inputs if 'global' in r[2])
    observed=sorted(_reference(r['DefiningReference']) for r in collector.catalog['References'])
    if expected!=observed:
        raise ValueError('Sidecar catalog/physical reference evidence differs.')
    files={_file(f) for f in data['SourceFiles']}
    if len(files)!=len(data['SourceFiles']) or list(sorted(files))!=data['SourceFiles']:
        raise ValueError('Invalid source file inventory.')
    for row in data['Positions']:
        if not isinstance(row,dict) or set(row)!= {'File','Line','Column','Operation','TargetId'}:
            raise ValueError('Invalid usage row shape.')
        target=row['TargetId']
        if type(target) is not int or not 0<=target<len(collector._targets) or row['File'] not in files:
            raise ValueError('Unknown usage target or source file.')
        collector.add(collector._targets[target],row['File'],row['Line'],row['Column'],row['Operation'])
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
