"""External request planning uses syntax counts and declarations, never oracle answers."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from csharp_assembly_types import assembly_types
from csharp_candidate_index import build, query, discover
from csharp_external_request_plan import (plan, read_requests, receiver_hints,
                                         matches_prefix_type, discovery_window)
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

    def test_receiver_spelling_disambiguates_without_claiming_resolution(self):
        owners={'Vendor.Target','Other.Target','Vendor.Unique','System.Int32'}
        qualified,simple=receiver_hints(owners,{
            ('global::Vendor.Target','parameter_candidate'):7,
            ('Vendor.Target','qualified_receiver_syntax'):3,
            ('Target','parameter_candidate'):99,  # ambiguous simple spelling
            ('Unique','local_candidate'):4,
            ('Vendor.Unique[]','parameter_candidate'):99,
            ('int','field_candidate'):2,
            ('Vendor.Unique?','parameter_candidate'):99,
            ('Unique','qualified_receiver_syntax'):99,
        })
        self.assertEqual(dict(qualified),{'Vendor.Target':10,'System.Int32':2})
        self.assertEqual(dict(simple),{'Vendor.Unique':4})

    def test_prefix_context_does_not_relabel_bound_or_real_members(self):
        raw=b"""class C { void M(Obj value) {
            _=System.Drawing.Color.Red;
            _=global::System.Drawing.Color.Red;
            _=value.System.Drawing;
        } }"""
        rows=list(discover(raw,'Case.cs',[],set(),{'System'}, {},False,True))
        markers=[(r['identifier']['name'],r.get('planning_prefix')) for r in rows]
        self.assertEqual([name for name,marker in markers if marker],['System','Drawing','Color','Drawing','Color'])
        self.assertEqual([name for name,marker in markers if not marker],['Red','Red','System','Drawing'])
        aliases=b'using System=Demo; class C {void M(){_=System.Drawing.Color.Red;}}'
        self.assertFalse(any(r.get('planning_prefix') for r in discover(aliases,'Case.cs',[],set(),{'System'}, {},False,True)))
        # A source-bound root is not an unqualified namespace hint.
        line=2  # root System on second line
        root=next(r for r in rows if r['identifier']['name']=='System' and r['line']==line)
        bound={(root['line'],root['column'],'Read'):[{'id':'C#1','owner':'C','name':'System','kind':'Property'}]}
        proven=list(discover(raw,'Case.cs',[],set(),{'System'},bound,False,True))
        self.assertFalse(any(r.get('planning_prefix') for r in proven if r['line']==line))

    def test_prefix_discount_needs_type_witness_and_retains_budget_candidates(self):
        chain='System.Drawing.Color.Red'
        self.assertTrue(matches_prefix_type('Drawing',chain,2,{'System.Drawing.Color'}))
        self.assertTrue(matches_prefix_type('Color',chain,3,{'System.Drawing.Color'}))
        self.assertFalse(matches_prefix_type('Drawing',chain,2,{'System.Drawing.Other'}))
        self.assertFalse(matches_prefix_type('Red',chain,4,{'System.Drawing.Color'}))
        counts={'System':100,'Drawing':95,'Bright':7,'Other':2}
        markers=[('System',chain,1,99),('Drawing',chain,2,95)]
        # Bright must enter the window despite not making raw top-two.
        self.assertIn('Bright',discovery_window(counts,markers,2))
        self.assertNotIn('Other',discovery_window(counts,markers,2))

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
            self.assertEqual(ranked['Suggestions'][0]['QualifiedReceiverHints'],2)
            self.assertTrue(ranked['Truncated'])
            self.assertEqual(ranked,plan(project,evaluated,broad,max_groups=1))
            self.assertEqual(plan(project,evaluated,broad,owner_prefixes=['Other'])['Requests'],[])
            output=root/'analysis-out/plan.json'
            output.write_text(json.dumps(result))
            self.assertEqual(read_requests(output),result)

            # The same evaluated inputs may be serialized differently. A stale
            # strict plan must fail, whereas explicit prior *names* may be
            # recataloged and rebound against the current independent evidence.
            evaluated.write_text(json.dumps(json.loads(evaluated.read_text()),indent=2,sort_keys=True))
            current_plan=root/'analysis-out/current-plan.json'
            current_plan.write_text(json.dumps(plan(project,evaluated,broad,max_groups=1)))
            tool=Path(__file__).with_name('xanylizer.py')
            cmd=[sys.executable,str(tool),'external-index','--project',str(project),
                 '--msbuild-json',str(evaluated)]
            strict=root/'analysis-out/strict.json'
            fail=subprocess.run(cmd+['--request-plan',str(output),'--output',str(strict)],
                                capture_output=True,text=True)
            self.assertNotEqual(fail.returncode,0)
            self.assertIn('External request plan inputs changed',fail.stderr)
            self.assertFalse(strict.exists())
            explicit=root/'analysis-out/explicit.json'
            prior=root/'analysis-out/prior.json'
            union=root/'analysis-out/union.json'
            for path,opts in (
                    (explicit,['--member','Example.Thing::Read','--member','Example.Thing::Size',
                               '--inherit-property','Read','--inherit-property','Size']),
                    (prior,['--prior-requests',str(output),'--inherit-plan']),
                    (union,['--request-plan',str(current_plan),'--prior-requests',str(output),
                            '--prior-requests',str(output),'--member','Example.Thing::Read','--inherit-plan'])):
                subprocess.run(cmd+opts+['--output',str(path)],check=True,capture_output=True)
            self.assertEqual(explicit.read_bytes(),prior.read_bytes())
            self.assertEqual(explicit.read_bytes(),union.read_bytes())
            self.assertEqual(len(json.loads(prior.read_bytes())['Positions']),3)
            self.assertNotEqual(json.loads(prior.read_bytes())['EvidenceSha256'],result['EvidenceSha256'])
            result['Requests'].append('Other::Unsupported')
            output.write_text(json.dumps(result))
            with self.assertRaisesRegex(ValueError,'Invalid external member request plan'):
                read_requests(output)
            invalid=root/'analysis-out/invalid.json'
            fail=subprocess.run(cmd+['--prior-requests',str(output),'--output',str(invalid)],
                                capture_output=True,text=True)
            self.assertNotEqual(fail.returncode,0)
            self.assertIn('Invalid external member request plan',fail.stderr)
            self.assertFalse(invalid.exists())


if __name__=='__main__':
    unittest.main()
