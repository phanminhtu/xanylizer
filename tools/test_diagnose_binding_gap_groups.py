"""Portable combined diagnostic smoke test; run as a standalone Python script."""
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import csharp_syntax_index as indexer
from diagnose_binding_gap_groups import install_combined, grouped_report, load_missing


def smoke():
    source = """namespace Demo {
 public class Row { public string Name {get;set;} public void Run(int x) {} }
 public class C {
   void Test(Row row, dynamic d) {
     row.Run(1);
     row.Run(1,2);
     _ = row.Name;
     _ = d.Name;
   }
 }
}
"""
    lines = source.splitlines()
    keys = [
        ('Case.cs', 5, lines[4].index('Run') + 1, 'Invocation'),
        ('Case.cs', 6, lines[5].index('Run') + 1, 'Invocation'),
        ('Case.cs', 7, lines[6].index('Name') + 1, 'Read'),
        ('Case.cs', 8, lines[7].index('Name') + 1, 'Read'),
        ('Case.cs', 9, 1, 'Read'),  # deliberately unseen anchor
    ]
    targets = {key: ['Demo.Expected'] for key in keys}
    with tempfile.TemporaryDirectory(prefix='xany-combined-gap-') as tmp:
        root = Path(tmp)
        project = root / 'Fixture.csproj'
        project.write_text('<Project/>', encoding='utf-8')
        (root / 'Case.cs').write_text(source, encoding='utf-8')
        (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\nmissing.json\n', encoding='utf-8')
        for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Fixture',
                     '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false',
                     'commit', '-qm', 'fixture']):
            subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
        evidence = root / 'msbuild.json'
        evidence.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':''},
                                       'Items':{'Compile':[{'Identity':'Case.cs'}]}}), encoding='utf-8')
        def snapshot(manifest):
            return {p.relative_to(manifest.parent).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in manifest.parent.rglob('*.json')}
        baseline = indexer.build_index(project, evidence)
        before = snapshot(baseline)
        shutil.rmtree(baseline.parent)
        traces, counts, restore = install_combined(indexer, targets, {keys[0]:False, keys[1]:False})
        try:
            manifest = indexer.build_index(project, evidence)
            after = snapshot(manifest)
        finally:
            restore()
        assert before == after, 'Instrumented build changed manifest or shard bytes'
        groups, positions = grouped_report(targets, traces, True)
        assert len(positions) == 5
        assert sum(group['missing_reference_count'] for group in groups) == len(keys)
        assert len([r for r in positions if r['event_count']]) == 4
        assert not any(counts()[key] for key in ('normalizer_errors','unrequested_events','unmapped_events'))
        assert positions[0]['stage'].startswith('invocation:selection:')
        assert positions[1]['stage'].startswith('invocation:selection:')
        assert positions[2]['emitted_at_position'] is True
        assert positions[-1]['stage'] == 'unseen'
        # Verified report counts and duplicate-row protection are independent
        # of the event collection and preserve multiple target identities.
        report = root / 'missing.json'
        report.write_text(json.dumps({'analyzer':'a'*40,'target':'b'*40,'invocations':2,'accesses':3,
             'rows':[{'file':k[0],'line':k[1],'column':k[2],'access':k[3],'member':'Demo.Expected',
                      'extension':False} for k in keys]}),encoding='utf-8')
        _, loaded = load_missing(report)
        assert loaded == targets
        print('PASS combined exact manifest and shards:',len(before),'files;',counts()['events'],'events;',
              len(groups),'groups')


if __name__ == '__main__':
    smoke()
