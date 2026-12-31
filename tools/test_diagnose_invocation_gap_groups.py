"""Opt-in synthetic smoke test for standalone invocation instrumentation."""
from pathlib import Path
import importlib.util
import json
import sys
import tempfile
import subprocess
import types
import shutil

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work.parent))
from diagnose_invocation_gap_groups import instrument, event
import csharp_syntax_index as original
from query_index import Index
from csharp_syntax import parse_source, source_position


def smoke():
    src = b"""namespace Demo { public class C {
        public void Sink(int count) { }
        public void Run(C c) {
            c.Sink(1);
            c.Sink(1, 2);
            c.NoSuchMember();
            Sink(1);
        }
    }}"""
    codec, tree = parse_source(src)
    position = {}
    pending = [tree.root_node]
    while pending:
        n = pending.pop()
        if n.type == 'invocation_expression':
            f = n.child_by_field_name('function')
            name = f.child_by_field_name('name') if f.type == 'member_access_expression' else f
            at = source_position(src, name, codec, 'Case.cs')
            position[at['line']] = ('Case.cs', at['line'], at['column'], 'Invocation')
        pending.extend(n.named_children)
    with tempfile.TemporaryDirectory(prefix='xany-gap-invocation-') as tmp:
        root = Path(tmp)
        project = root / 'Fixture.csproj'
        project.write_text('<Project/>')
        (root / 'Case.cs').write_bytes(src)
        (root / '.gitignore').write_text('analysis-out/\n')
        subprocess.run(['git','-C',tmp,'init','-q'], check=True)
        subprocess.run(['git','-C',tmp,'add','.'], check=True)
        subprocess.run(['git','-C',tmp,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture'], check=True)
        evaluated = root / 'msbuild.json'
        evaluated.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':''},
                                          'Items':{'Compile':[{'Identity':'Case.cs'}]}}))
        baseline=Index(original.build_index(project,evaluated))
        def snapshot(index):
            result={}
            for owner,path,_,_,_,digest,*_ in index.data['Types']:
                shard=index.verified_shard((index.path.parent/path).resolve(),digest)
                result[owner]=shard
            return result
        expected=snapshot(baseline)
        shutil.rmtree(root/'analysis-out')
        records=[]
        module=types.ModuleType('instrumented_invocation_gap')
        module.__file__=original.__file__
        def callback(stage,line,local):
            record=event(stage,line,local)
            if record:
                records.append(record)
        module._gap_event=callback
        code=instrument(Path(original.__file__).read_text(), [position[i] for i in (4,5,6)])
        exec(compile(code,original.__file__,'exec'), module.__dict__)
        got=snapshot(Index(module.build_index(project,evaluated)))
        assert got==expected, 'Index shard contents changed'
        assert set(r['line'] for r in records)=={4,5,6}, records
        assert any(r['line']==5 and r['stage']=='invocation:selection:end' and r.get('target_id') is None for r in records),records
        assert any(r['line']==6 and r['stage'].startswith('invocation:collector') for r in records),records
        return records


if __name__=='__main__':
    print(json.dumps(smoke(),indent=2))
