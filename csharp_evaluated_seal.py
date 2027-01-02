"""Fail-closed reuse of an explicit static MSBuild compiler-input snapshot.

This does not evaluate MSBuild, run a build, restore packages or authorize
edits. General SDK projects/targets/conditions are intentionally unsupported:
arbitrary build logic can vary Compile, references and defines with C# bytes.
Only a recursively literal explicit graph is independently checked here.
"""
import argparse
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

from project_evidence import local_path,pe_info

FORMAT='StaticEvaluatedCompilerInputs/v1'
PROFILE='explicit_literal_graph_no_sdk_targets_generators'
PROPERTIES={'TargetFramework','DefineConstants','ImplicitUsings','UsingMicrosoftNETSdk',
            'LangVersion','Nullable','OutputType','AssemblyName','RootNamespace','Configuration','Platform'}
REQUIRED={'TargetFramework','DefineConstants','ImplicitUsings','UsingMicrosoftNETSdk'}
_LIMIT=4*1024*1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fail(message):
    raise ValueError(message)


def ordinary_path(path):
    """Reject symlinks/aliases anywhere in a pinned physical input path."""
    path=Path(path).absolute()
    if path.resolve()!=path or not path.is_file() or path.is_symlink():
        fail('Expected an ordinary existing physical input file: '+str(path))
    return path


def literal(value,what,allow_empty=False,semicolon=False):
    if (not isinstance(value,str) or value!=value.strip() or not (value or allow_empty) or
            any(t in value for t in ('$(', '@(', '%(', '*','?','\n','\r','%')) or
            not semicolon and ';' in value):
        fail('Unsupported nonliteral '+what+'.')
    return value


def path_value(value,base,root,what,inside):
    value=literal(value,what)
    if inside and (Path(value).is_absolute() or '..' in value.replace('\\','/').split('/')):
        fail('Compile/import paths must be ordinary project-relative literals.')
    path=local_path(value,base)
    if path is None:
        fail('Unsupported physical '+what+' path.')
    # local_path resolves links; compare against unresolved literal path too.
    raw=Path(base)/value.replace('\\','/')
    mapped=ordinary_path(raw)
    if mapped!=path or inside and not mapped.is_relative_to(root):
        fail('Linked or outside-project '+what+' path.')
    return mapped


def static_graph(project):
    project=ordinary_path(project)
    root=project.parent
    files,properties,compile_files,references={}, {}, [], []
    stack=[]
    def visit(path):
        if path in stack or path in files or len(files)>=64:
            fail('Repeated, cyclic or oversized static import graph.')
        stack.append(path)
        if path.stat().st_size>_LIMIT:
            fail('Oversized project/import XML.')
        raw=path.read_bytes()
        if len(raw)>_LIMIT or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
            fail('Unsupported project/import XML.')
        try:
            node=ET.fromstring(raw)
        except ET.ParseError as error:
            fail('Malformed project/import XML: '+str(error))
        ns='{http://schemas.microsoft.com/developer/msbuild/2003}' if node.tag.startswith('{') else ''
        if node.tag!=ns+'Project' or node.attrib:
            fail('Static evaluated reuse requires Project without SDK, attributes or implicit imports.')
        files[path.relative_to(root).as_posix()]=digest(raw)
        for child in node:
            if child.tag==ns+'Import' and set(child.attrib)=={'Project'} and not list(child):
                imported=path_value(child.attrib['Project'],path.parent,root,'Import',True)
                if imported.suffix.lower() not in ('.props','.targets','.proj'):
                    fail('Unsupported static import file kind.')
                visit(imported)
            elif child.tag==ns+'PropertyGroup' and not child.attrib:
                for prop in child:
                    name=prop.tag.removeprefix(ns)
                    if (prop.tag!=ns+name or name not in PROPERTIES or prop.attrib or list(prop) or name in properties):
                        fail('Unknown, conditional or repeated static property.')
                    value=literal(prop.text or '',name,allow_empty=True,semicolon=name=='DefineConstants')
                    properties[name]=value
            elif child.tag==ns+'ItemGroup' and not child.attrib:
                for item in child:
                    if set(item.attrib)!={'Include'} or list(item):
                        fail('Only literal Include items without metadata are supported.')
                    if item.tag==ns+'Compile':
                        target=path_value(item.attrib['Include'],root,root,'Compile',True)
                        if target.suffix.lower()!='.cs' or target in compile_files:
                            fail('Expected unique explicit C# compile input.')
                        compile_files.append(target)
                    elif item.tag==ns+'ReferencePath':
                        target=path_value(item.attrib['Include'],root,root,'ReferencePath',False)
                        if target in references:
                            fail('Duplicate explicit reference input.')
                        references.append(target)
                    else:
                        fail('Only explicit Compile and resolved ReferencePath items are supported.')
            else:
                fail('Unsupported project/import declaration (SDK, target, condition or dynamic item).')
        stack.pop()
    visit(project)
    if not REQUIRED <= properties.keys() or not compile_files or not references:
        fail('Static graph requires literal framework/defines/using options, Compile and ReferencePath.')
    if properties['UsingMicrosoftNETSdk'].lower()!='false' or properties['ImplicitUsings'].lower() not in ('disable','false'):
        fail('Implicit SDK and generated imports are not supported.')
    if not re.fullmatch(r'net(?:4[5-8][0-9]?|[5-9]\.[0-9]+)',properties['TargetFramework']):
        fail('Unsupported static target framework.')
    return project,files,properties,compile_files,references


def source_inventory(root):
    """File-name inventory only, no unrelated C# source text reads."""
    result=[]
    def unreadable(error):
        fail('Cannot verify complete source-file membership: '+str(error))
    for folder,dirs,files in os.walk(root,followlinks=False,onerror=unreadable):
        folder=Path(folder)
        if folder==root:
            dirs[:]=[d for d in dirs if d not in ('.git','analysis-out')]
        if any((folder/name).is_symlink() for name in dirs):
            fail('Linked project directory prevents static source inventory.')
        for name in files:
            if name.lower().endswith('.cs'):
                path=ordinary_path(folder/name)
                result.append(path.relative_to(root).as_posix())
    return sorted(result)


def tracked_compile(project,compile_files):
    root=project.parent
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.PIPE)
    if Path(git('rev-parse','--show-toplevel').decode().strip()).resolve()!=root:
        fail('Static evaluated reuse requires the project at its Git checkout root.')
    rows=git('ls-files','-v','-z').decode().split('\0')
    if any(row and (row[0].islower() or row[0]=='S') for row in rows):
        fail('Hidden Git worktree flags prevent verified input reuse.')
    names={row[2:] for row in rows if row}
    if any(path.relative_to(root).as_posix() not in names for path in compile_files):
        fail('Every explicit Compile input must already be tracked.')


def evaluated_inputs(project,evaluated,graph_files,properties,compile_files,references):
    evaluated=ordinary_path(evaluated)
    if evaluated.stat().st_size>16*_LIMIT:
        fail('Oversized evaluated export.')
    raw=evaluated.read_bytes()
    if len(raw)>16*_LIMIT:
        fail('Oversized evaluated export.')
    data=json.loads(raw)
    if not isinstance(data,dict) or set(data)-{'Items','Properties'} or not isinstance(data.get('Items'),dict) or not isinstance(data.get('Properties'),dict):
        fail('Expected literal evaluated Items/Properties export without target output.')
    values=data['Properties']
    allowed={'MSBuildProjectFullPath','TargetFrameworks'} | PROPERTIES
    if (set(values)-allowed or values.get('TargetFrameworks','') or
            values.get('MSBuildProjectFullPath')!=str(project) or
            any(values.get(name)!=value for name,value in properties.items()) or
            any(value for name,value in values.items() if name not in properties and name not in ('MSBuildProjectFullPath','TargetFrameworks'))):
        fail('Evaluated properties differ from the literal static graph.')
    items=data['Items']
    if set(items)!={'Compile','ReferencePath'} or not all(isinstance(items[n],list) for n in items):
        fail('Unexpected evaluated item groups.')
    builtin={'Identity','FullPath','RootDir','Filename','Extension','RelativeDir','Directory','RecursiveDir',
             'ModifiedTime','CreatedTime','AccessedTime','DefiningProjectFullPath','DefiningProjectDirectory',
             'DefiningProjectName','DefiningProjectExtension','Aliases','EmbedInteropTypes'}
    imports={project.parent/name for name in graph_files}
    for kind,expected in [('Compile',compile_files),('ReferencePath',references)]:
        actual=[]
        for row in items[kind]:
            if (not isinstance(row,dict) or set(row)-builtin or not isinstance(row.get('Identity'),str) or
                    row.get('Aliases','') not in ('','global') or str(row.get('EmbedInteropTypes','')).lower() not in ('','false') or
                    any(row.get(key) for key in ('Link','Generator','AutoGen','DesignTime','DependentUpon','AdditionalFiles','Analyzer'))):
                fail('Unsupported evaluated item metadata.')
            if row.get('DefiningProjectFullPath') and ordinary_path(row['DefiningProjectFullPath']) not in imports:
                fail('Evaluated item came from an unsealed imported project.')
            path=path_value(row['Identity'],project.parent,project.parent,kind,kind=='Compile')
            if row.get('FullPath') and ordinary_path(row['FullPath'])!=path:
                fail('Evaluated identity does not match its physical path.')
            actual.append(path)
        if actual!=expected:
            fail('Evaluated '+kind+' list differs from literal declared membership/order.')
    return digest(raw)


def snapshot(project,evaluated,*,hash_references=True):
    project,files,properties,compile_files,references=static_graph(project)
    tracked_compile(project,compile_files)
    sha=evaluated_inputs(project,evaluated,files,properties,compile_files,references)
    result={'Format':FORMAT,'Profile':PROFILE,'Project':str(project),'EvaluatedSha256':sha,
            'GraphFiles':files,'CompileFiles':[p.relative_to(project.parent).as_posix() for p in compile_files],
            'SourceInventory':source_inventory(project.parent),'ReferencePaths':[str(p) for p in references]}
    if hash_references:
        hashes={}
        for path in references:
            with path.open('rb') as stream:
                if not path.stat().st_size:
                    fail('Expected existing managed CLR reference.')
                with mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ) as raw:
                    if pe_info(raw)['format']!='managed_pe':
                        fail('Expected existing managed CLR reference.')
                    hashes[str(path)]=digest(raw)
        result['ReferenceHashes']=hashes
    return result


def capture(project,evaluated,output):
    output=Path(output).absolute()
    root=ordinary_path(project).parent
    resolved=output.resolve()
    if (resolved!=output or output.exists() or output.is_symlink() or not output.parent.is_dir() or output.parent.is_symlink() or
            resolved.is_relative_to(root/'analysis-out'/'python-syntax') or
            resolved.is_relative_to(root) and not resolved.is_relative_to(root/'analysis-out')):
        fail('Seal must be a new local file under analysis-out (outside V2) or outside the checkout.')
    value=snapshot(project,evaluated)
    # Store immutable proof only, no C# bytes and no source digest pin.
    if snapshot(project,evaluated)!=value:
        fail('Static graph changed during seal capture.')
    with output.open('x',encoding='utf-8') as stream:
        json.dump(value,stream,sort_keys=True,separators=(',',':'))
        stream.write('\n')
    return value


class EvaluatedSeal:
    def __init__(self,project,evaluated,seal):
        self.project=ordinary_path(project)
        self.evaluated=ordinary_path(evaluated)
        self.path=ordinary_path(seal)
        if self.path.stat().st_size>_LIMIT:
            fail('Oversized evaluated input seal.')
        raw=self.path.read_bytes()
        if len(raw)>_LIMIT:
            fail('Oversized evaluated input seal.')
        self.seal_hash=digest(raw)
        self.proof=json.loads(raw)
        self.verify()

    def verify(self):
        if digest(ordinary_path(self.path).read_bytes())!=self.seal_hash or snapshot(self.project,self.evaluated)!=self.proof:
            fail('Static compiler input seal changed or graph/compile membership/reference bytes differ; re-evaluate.')
        return self.proof

    def __call__(self,sources,reference_hashes,evidence_sha):
        # Existing V2 final source/reference byte checks already ran. Verify
        # those actual inputs and graph again just before index publication.
        if (set(sources)!=set(self.proof['CompileFiles']) or reference_hashes!=self.proof['ReferenceHashes'] or
                evidence_sha!=self.proof['EvaluatedSha256']):
            fail('Built source index does not match the sealed compile/reference graph.')
        self.verify()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['capture','verify'])
    p.add_argument('--project',type=Path,required=True)
    p.add_argument('--evaluated',type=Path,required=True)
    p.add_argument('--seal',type=Path,required=True)
    args=p.parse_args()
    try:
        value=(capture(args.project,args.evaluated,args.seal) if args.action=='capture' else
               EvaluatedSeal(args.project,args.evaluated,args.seal).proof)
        print(json.dumps({'Profile':value['Profile'],'CompileFiles':len(value['CompileFiles']),
                          'References':len(value['ReferencePaths']),'FreshCompilerClaim':False}))
    except (OSError,ValueError,TypeError,KeyError,ET.ParseError,subprocess.CalledProcessError) as error:
        p.error(str(error))


if __name__=='__main__':
    main()
