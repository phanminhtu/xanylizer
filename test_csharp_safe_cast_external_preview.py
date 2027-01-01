"""Exact external usage-backed GetObjectValue preview guards."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from csharp_safe_cast_external_preview import (external_safe_cast_preview,exact_object_local_or_parameter,
                                                direct_reference_cast,RUNTIME_HELPERS,MEMBER)
from csharp_syntax import parse_source

SOURCE='''using System.Runtime.CompilerServices;
namespace Sample {
    public class Other { public object GetObjectValue(object value) => value; }
    public class Own {
        public string Text(object value) => (string)RuntimeHelpers.GetObjectValue(value);
        public int[] Array(object value) { object local = value; return (int[])RuntimeHelpers.GetObjectValue(local); }
        public string[,] Matrix(object value) => (string[,])RuntimeHelpers.GetObjectValue(value);
        public int Number(object value) => (int)RuntimeHelpers.GetObjectValue(value);
        public string LocalReturn(object value) { object copy = RuntimeHelpers.GetObjectValue(value); return (string)copy; }
        public string Trivia(object value) => (string)RuntimeHelpers.GetObjectValue(/* keep */ value);
        public string Shadow(Other RuntimeHelpers, object value) => (string)RuntimeHelpers.GetObjectValue(value);
        public string Inferred(object value) { var copy = value; return (string)RuntimeHelpers.GetObjectValue(copy); }
    }
}
'''


class ExternalSafeCastPreviewTests(unittest.TestCase):
    def lexical(self, body, parameters='object value'):
        raw=f'class C {{ string Run({parameters}) {{ {body} }} }}'.encode()
        codec,tree=parse_source(raw)
        pending=[tree.root_node]
        while pending:
            node=pending.pop()
            if node.type=='invocation_expression':
                fn=node.child_by_field_name('function')
                if b'GetObjectValue' in raw[fn.start_byte:fn.end_byte]:
                    value=node.child_by_field_name('arguments').named_children[0].named_children[0]
                    return exact_object_local_or_parameter(value,raw,codec),direct_reference_cast(node,raw,codec)
            pending.extend(node.named_children)
        self.fail('No invocation')

    def test_ordinary_explicit_object_direct_cast(self):
        self.assertEqual(self.lexical('return (string)RuntimeHelpers.GetObjectValue(value);'),(True,True))
        self.assertEqual(self.lexical('object local = value; return (string[])RuntimeHelpers.GetObjectValue(local);'),(True,True))
        self.assertEqual(self.lexical('return (int[,])RuntimeHelpers.GetObjectValue(value);'),(True,True))
        self.assertEqual(self.lexical('return (int)RuntimeHelpers.GetObjectValue(value);'),(True,False))
        self.assertEqual(self.lexical('object local = RuntimeHelpers.GetObjectValue(value); return (string)local;'),(True,False))

    def test_lexical_abstention(self):
        for body,params in (
            ('var local = value; return (string)RuntimeHelpers.GetObjectValue(local);','object value'),
            ('object local = value, copy = value; return (string)RuntimeHelpers.GetObjectValue(local);','object value'),
            ('return (string)RuntimeHelpers.GetObjectValue(value);','dynamic value'),
            ('return (string)RuntimeHelpers.GetObjectValue(value);','ref object value'),
            ('return (string)RuntimeHelpers.GetObjectValue(value);','string value'),
            ('System.Func<string> f = () => (string)RuntimeHelpers.GetObjectValue(value); return f();','object value'),
            ('return (string)RuntimeHelpers.GetObjectValue(local); object local = value;','object value'),
            ('return (string)RuntimeHelpers.GetObjectValue(field);','object value'),
        ):
            with self.subTest(body=body,params=params):
                self.assertFalse(self.lexical(body,params)[0])

    def test_real_reference_snapshot_and_freshness_when_supplied(self):
        reference=os.environ.get('XANY_CATALOG_NET48_REFERENCE') or os.environ.get('XANY_CATALOG_NET9_REFERENCE')
        if not reference:
            self.skipTest('Requires real mscorlib or System.Runtime CLI reference')
        from csharp_external_usage import collector_from_evidence
        from csharp_syntax_index import build_index
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve()
            project=root/'Fixture.csproj'; project.write_text('<Project/>')
            path=root/'Case.cs'; path.write_text(SOURCE)
            (root/'.gitignore').write_text('analysis-out/\n')
            for args in (['init','-q'],['add','.'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture']):
                subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
            output=root/'analysis-out'; output.mkdir()
            evidence=output/'msbuild.json'
            ref=output/Path(reference).name
            ref.write_bytes(Path(reference).read_bytes())
            evidence.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':''},
                        'Items':{'Compile':[{'Identity':'Case.cs'}],'ReferencePath':[{'Identity':str(ref)}]}}))
            collector=collector_from_evidence(project,evidence,{RUNTIME_HELPERS:[MEMBER]},resolve_forwarders=True)
            report=build_index(project,evidence,external_usage=collector)
            sidecar=output/'usage.json'; sidecar.write_text(json.dumps(report))
            sha=hashlib.sha256(sidecar.read_bytes()).hexdigest()
            result=external_safe_cast_preview(project,evidence,sidecar,sha,path,diff=True)
            self.assertEqual(len(result['edits']),3)
            self.assertIn('(string)(value)',result['diff'])
            self.assertFalse(result['Validated']); self.assertFalse(result['writes_source'])
            self.assertEqual(path.read_text(),SOURCE)
            with self.assertRaises(ValueError):
                external_safe_cast_preview(project,evidence,sidecar,'0'*64,path)
            old_evidence=evidence.read_bytes()
            evidence.write_bytes(old_evidence+b'\n')
            with self.assertRaises(ValueError):
                external_safe_cast_preview(project,evidence,sidecar,sha,path)
            evidence.write_bytes(old_evidence)
            original_ref=ref.read_bytes()
            ref.write_bytes(original_ref+b'\x00')
            with self.assertRaises(ValueError):
                external_safe_cast_preview(project,evidence,sidecar,sha,path)
            ref.write_bytes(original_ref)
            path.write_text(SOURCE+'\n')
            with self.assertRaises(ValueError):
                external_safe_cast_preview(project,evidence,sidecar,sha,path)


if __name__=='__main__':
    unittest.main()
