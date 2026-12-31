"""Synthetic local validation: access instrumentation preserves exact manifest."""
import hashlib
import inspect
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
import csharp_syntax_index as indexer
import diagnose_access_gap_groups as diag

def smoke():
    source = '''namespace Demo {
        public class Row { public string Name { get; set; } }
        public class Caller {
            public string Field {get;set;}
            public void Run(Row row, dynamic unknown) {
                _ = row.Name;
                _ = unknown.Name;
                _ = Field;
            }
        }
    }
    '''
    lines = source.splitlines()
    keys = [('Case.cs', 6, lines[5].index('Name') + 1, 'Read'),
            ('Case.cs', 7, lines[6].index('Name') + 1, 'Read'),
            ('Case.cs', 8, lines[7].index('Field') + 1, 'Read')]
    events = []
    with tempfile.TemporaryDirectory(prefix='xany-access-diag-') as temp:
        root = Path(temp)
        project = root / 'Fixture.csproj'
        project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>')
        (root / 'Case.cs').write_text(source)
        (root / '.gitignore').write_text('analysis-out/\n')
        evidence = root / 'msbuild.json'
        evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''}, 'Items': {'Compile': [{'Identity':'Case.cs'}]}}))
        def git(*args):
            subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
        git('init','-q')
        git('add','.')
        git('-c','user.name=Binding Test','-c','user.email=test@example.invalid','-c','commit.gpgsign=false','commit','-qm','fixture')
        manifest = indexer.build_index(project,evidence,model_cache=None)
        expected = hashlib.sha256(manifest.read_bytes()).hexdigest()
        # Compare all shard bytes as well as exact manifest.
        previous = {p.relative_to(manifest.parent).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in manifest.parent.rglob('*.json')}
        shutil.rmtree(manifest.parent)
        original = indexer._build_index
        def callback(stage, line, locals_):
            value = diag.event(stage,line,locals_)
            if value: events.append(value)
        indexer.__dict__['_gap_event'] = callback
        try:
            # Intentionally instrument just function source, as the root combines.
            exec(compile(diag.instrument(inspect.getsource(original),keys),'<gap-diag>','exec'), indexer.__dict__)
            manifest = indexer.build_index(project,evidence,model_cache=None)
            got = hashlib.sha256(manifest.read_bytes()).hexdigest()
            after = {p.relative_to(manifest.parent).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in manifest.parent.rglob('*.json')}
        finally:
            indexer._build_index = original
            del indexer.__dict__['_gap_event']
        assert got == expected and previous == after, (got,expected)
        assert events
        by_key = {k:[e for e in events if list(k) in e['keys']] for k in keys}
        for key, rows in by_key.items():
            assert rows, key
            emitted = any(e['stage'].endswith(':emitted') for e in rows)
            assert emitted == (key[1] != 7), (key, emitted, rows)
            print(key, 'events=',len(rows),'emitted=',emitted)
        print('PASS exact manifest+shards',len(previous),'events',len(events))
        # The unbound position should record a known lexical context and no target.
        assert any(e.get('context_known') is True for e in by_key[keys[1]])
        assert any(e.get('target_known') is False or e.get('target_owner_known') is False for e in by_key[keys[1]])


if __name__ == '__main__':
    smoke()
