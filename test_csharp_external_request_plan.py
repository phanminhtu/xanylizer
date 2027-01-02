"""External request planning uses syntax counts and declarations, never oracle answers."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from csharp_assembly_types import assembly_types
from csharp_candidate_index import build, query
from csharp_external_request_plan import plan, read_requests
from csharp_syntax_index import build_index
from test_csharp_external_catalog import fixture


class DiscoveryTests(unittest.TestCase):
    def test_metadata_names_are_only_candidates(self):
        payload=assembly_types(fixture(private_overload=True),identity_requests={},
                               identity_discovery_names={'Size','Read','Absent'})
        self.assertEqual(payload['discovered'],{'Example.Thing':['Read','Size']})
        self.assertEqual(payload['defined'],{})
        payload=assembly_types(fixture(forward=True),identity_requests={},identity_discovery_names={'Read'})
        self.assertEqual(payload['discovered'],{})

    @unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                         importlib.util.find_spec('tree_sitter_c_sharp'),'Requires Tree-sitter C#')
    def test_new_names_bounded_plan_and_required_groups(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            project=root/'Fixture.csproj'
            project.write_text('<Project/>')
            (root/'Test.cs').write_text('class C { void M(Example.Thing x) { x.Read(); x.Read(); var s=x.Size; } }')
            (root/'Tiny.dll').write_bytes(fixture())
            (root/'.gitignore').write_text('analysis-out/\nmsbuild.json\n')
            for cmd in (['init','-q'],['add','.'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture']):
                subprocess.run(['git','-C',str(root),*cmd],check=True,capture_output=True)
            evaluated=root/'msbuild.json'
            evaluated.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':''},
                'Items':{'Compile':[{'Identity':'Test.cs'}],'ReferencePath':[{'Identity':'Tiny.dll'}]}}))
            index=build_index(project,evaluated)
            plain=root/'analysis-out/plain.sqlite'
            broad=root/'analysis-out/broad.sqlite'
            build(index,plain)
            build(index,broad,include_external_names=True)
            self.assertEqual(query(plain,name='Read')['total'],0)
            self.assertEqual(query(broad,name='Read')['total'],2)
            with self.assertRaisesRegex(ValueError,'all-qualified'):
                plan(project,evaluated,plain)
            # The planner itself never reads source bytes.
            read=Path.read_bytes
            def no_source(path):
                if path.suffix=='.cs':
                    raise AssertionError('Planner read source.')
                return read(path)
            with patch.object(Path,'read_bytes',no_source):
                result=plan(project,evaluated,broad,max_groups=1,required=['Example.Thing::Size'])
                ranked=plan(project,evaluated,broad,max_groups=1)
            self.assertEqual(result['Requests'],['Example.Thing::Size','Example.Thing::Read'])
            self.assertEqual(ranked['Requests'],['Example.Thing::Read'])
            self.assertTrue(ranked['Truncated'])
            self.assertEqual(ranked,plan(project,evaluated,broad,max_groups=1))
            self.assertEqual(plan(project,evaluated,broad,owner_prefixes=['Other'])['Requests'],[])
            output=root/'analysis-out/plan.json'
            output.write_text(json.dumps(result))
            self.assertEqual(read_requests(output),result)
            result['Requests'].append('Other::Unsupported')
            output.write_text(json.dumps(result))
            with self.assertRaisesRegex(ValueError,'Invalid external member request plan'):
                read_requests(output)


if __name__=='__main__':
    unittest.main()
