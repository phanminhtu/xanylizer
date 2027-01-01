"""Opt-in exact Enumerable.Where identity and bounded predicate binding."""
from pathlib import Path
import os
import copy
import json
import subprocess
import tempfile
import unittest

from csharp_external_catalog import external_member_catalog
from csharp_external_linq_binding import OWNER,SEQ,PREDICATES,RESULT_SEQ,PROJECTIONS,exact_where_row,exact_select_row,select_projection_type
from csharp_external_generic_property_binding import closed_generic_owner
from csharp_receiver_binding import ReceiverBindings


class LinqWhereTests(unittest.TestCase):
    def test_genuine_framework_definition_if_supplied(self):
        for name in ('XANY_WHERE_NET48_REFERENCE','XANY_WHERE_NET9_REFERENCE'):
            path=os.environ.get(name)
            if not path:
                continue
            with self.subTest(reference=name):
                items=[{'FullPath':path}]
                requests={OWNER:['Where']}
                old=external_member_catalog(items,Path('Fixture.csproj'),requests)
                self.assertFalse(old['Members'])
                result=external_member_catalog(items,Path('Fixture.csproj'),requests,linq_extensions=True)
                self.assertTrue(result['LinqExtensions'])
                self.assertFalse(result['Unresolved'])
                self.assertEqual(len(result['Members']),2)
                self.assertTrue(all(exact_where_row(row) for row in result['Members']))
                self.assertEqual({row['PredicateArity'] for row in result['Members']},{1,2})
                self.assertEqual({tuple(row['ParameterTypes']) for row in result['Members']},
                                 {(SEQ,PREDICATES[1]),(SEQ,PREDICATES[2])})

    def test_exact_select_definition_if_supplied(self):
        from csharp_external_usage import validate_catalog
        for name in ('XANY_WHERE_NET48_REFERENCE','XANY_WHERE_NET9_REFERENCE'):
            path=os.environ.get(name)
            if not path:
                continue
            with self.subTest(reference=name):
                items=[{'FullPath':path}]
                requests={OWNER:['Where','Select']}
                old=external_member_catalog(items,Path('Fixture.csproj'),requests)
                self.assertFalse(old['Members'])
                result=external_member_catalog(items,Path('Fixture.csproj'),requests,linq_extensions=True)
                rows=[row for row in result['Members'] if row['MetadataName']=='Select']
                self.assertEqual(len(rows),2)
                self.assertTrue(all(exact_select_row(row) for row in rows))
                self.assertEqual({row['ProjectionArity'] for row in rows},{1,2})
                self.assertEqual({tuple(row['ParameterTypes']) for row in rows},
                                 {(SEQ,PROJECTIONS[1]),(SEQ,PROJECTIONS[2])})
                self.assertTrue(all(row['ReturnType']==RESULT_SEQ for row in rows))
                validate_catalog(result)
                for key,value in (('GenericArity',1),('ReturnType',SEQ),('ProjectionArity',3),
                                  ('PredicateArity',1),('IsExtension',False)):
                    bad=copy.deepcopy(result)
                    target=next(row for row in bad['Members'] if row['MetadataName']=='Select')
                    target[key]=value
                    with self.subTest(key=key):
                        with self.assertRaises(ValueError):
                            validate_catalog(bad)
                bad=copy.deepcopy(result)
                bad['Members'].remove(next(row for row in bad['Members'] if row['MetadataName']=='Select'))
                with self.assertRaises(ValueError):
                    validate_catalog(bad)

    def test_exact_scalar_projection_and_abstentions(self):
        from csharp_syntax import parse_source
        def infer(expression,names=('value',),element='#int'):
            raw=('class C { void F(){ var a = xs.Select(value => '+expression+'); } }').encode()
            codec,tree=parse_source(raw)
            pending=[tree.root_node]
            while pending:
                node=pending.pop()
                if node.type=='lambda_expression':
                    return select_projection_type(node.child_by_field_name('body'),names,element,'C',raw,codec,
                                                  ReceiverBindings(['C']))
                pending.extend(node.named_children)
        for expr,expected in (('value','int'),('value + 1','int'),('value > 0','bool'),('"text"','string'),
                              ('true','bool'),('1L','long'),('3.0','double')):
            with self.subTest(expr=expr):
                self.assertEqual(infer(expr),expected)
        self.assertEqual(infer('index',('value','index')),'int')
        for expr in ('value.ToString()','new C()','value[0]','null','"utf8"u8','Other','(long)value'):
            with self.subTest(expr=expr):
                self.assertIsNone(infer(expr))

    def test_real_reference_scope_and_closed_projection_if_supplied(self):
        from csharp_external_usage import collector_from_evidence
        from csharp_syntax_index import build_index
        selected=os.environ.get('XANY_WHERE_NET48_REFERENCE') or os.environ.get('XANY_WHERE_NET9_REFERENCE')
        if not selected:
            self.skipTest('Requires real framework CLI assembly references')
        path=Path(selected).resolve()
        refs=[path,path.parent/('mscorlib.dll' if path.name=='System.Core.dll' else 'System.Runtime.dll')]
        for shadow in (False,True):
            with self.subTest(shadow=shadow),tempfile.TemporaryDirectory() as directory:
                root=Path(directory).resolve()
                project=root/'Fixture.csproj'; project.write_text('<Project/>')
                custom='public static class Extensions { public static IEnumerable<int> Select(this IEnumerable<int> v, Func<int,int> f) => v; }' if shadow else ''
                source='''using System; using System.Linq; using System.Collections.Generic;
namespace Demo { '''+custom+''' public class C { public void Run(IEnumerable<int> items) {
                    var a=items.Select(v=>v);
                    var b=items.Select((v,i)=>v+i);
                    var c=items.Select(v=>v.ToString());
                    var d=items.Select(v=>new C());
                } } }'''
                (root/'Case.cs').write_text(source); (root/'.gitignore').write_text('analysis-out/\n')
                for args in (['init','-q'],['add','.'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture']):
                    subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
                output=root/'analysis-out'; output.mkdir()
                evidence=output/'msbuild.json'
                evidence.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':''},
                            'Items':{'Compile':[{'Identity':'Case.cs'}],'ReferencePath':[{'Identity':str(ref)} for ref in refs]}}))
                collector=collector_from_evidence(project,evidence,{OWNER:['Select']},linq_extensions=True)
                report=build_index(project,evidence,external_usage=collector)
                self.assertEqual(len(report['Positions']),0 if shadow else 2)

    def test_closed_receiver_can_preserve_exact_reference_without_changing_default(self):
        name='System.Collections.Generic.IEnumerable'+chr(96)+'1'
        reference='@external::'+name+'<#int>'
        bindings=ReceiverBindings(['C'],external_types={name:('interface',(),frozenset())})
        self.assertEqual(closed_generic_owner(reference,bindings),(name,1))
        self.assertEqual(closed_generic_owner(reference,bindings,include_reference=True),(name,1,reference))
        self.assertIsNone(closed_generic_owner('@external::'+name+'<!T>',bindings,include_reference=True))

if __name__=='__main__':unittest.main()
