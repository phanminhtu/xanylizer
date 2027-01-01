"""Exact nested nominal method binding and class conversion guards."""
import copy
import hashlib
import json
import os
import runpy
from pathlib import Path
import tempfile
import unittest

from csharp_assembly_types import reference_types
from csharp_external_catalog import external_member_catalog
from csharp_external_method_binding import bind_external_invocation
from csharp_external_nested_method import exact_class_conversion
from csharp_external_usage import validate_catalog
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source
from test_csharp_nominal_property_catalog import nominal_fixture
from test_csharp_external_property_chain import ChainCatalog


class NestedMethodTests(unittest.TestCase):
    def model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'Holder.dll').write_bytes(nominal_fixture(nested=True))
            (root/'PayloadLib.dll').write_bytes(nominal_fixture('PayloadLib',definition=True,nested=True))
            items=[{'FullPath':str(path)} for path in root.glob('*.dll')]
            types,_=reference_types(items,root/'Fixture.csproj',{'Value','Add'})
            catalog=external_member_catalog(items,root/'Fixture.csproj',{'Example.Holder':['Value']},
                                             nominal_properties=True,nested_methods=True)
        # Synthetic method row only for binder guard tests. Actual MethodDef
        # and exact accessor/signature proofs are verified by compiler fixtures.
        identity=catalog['Members'][0]['ReturnTypeIdentity']
        method={k:identity[k] for k in ('DefiningReference','AssemblyIdentity','ModuleMvid','MetadataOwner','Attribution','EnclosingTypeTokens')}
        formal={k:identity[k] for k in ('DefiningReference','AssemblyIdentity','ModuleMvid','Attribution')}
        formal.update(MetadataOwner='Example.Outer',MetadataToken=identity['EnclosingTypeTokens'][0],TypeKind='class')
        method.update(MetadataName='Add',MetadataToken=0x06000009,Kind='Method',
                      DocumentationId='M:Example.Outer.Payload.Add(Example.Outer)',
                      DeclaringNestedTypeToken=identity['MetadataToken'],NestedMethod=True,
                      NominalParameterIdentity=formal,ParameterTypes=['Example.Outer'],ReturnType='System.Void',
                      RequiredParameters=True,IsStatic=False)
        catalog['Members'].append(method)
        types['Example.Other']=('class',(),frozenset(),'')
        validate_catalog(catalog)
        return types,catalog

    def bind(self,body,types,catalog):
        raw=f'namespace Sample {{ class C {{ void Run(Example.Holder h, Example.Outer arg, Example.Other other, dynamic unknown) {{ {body} }} }} }}'.encode()
        codec,tree=parse_source(raw);bindings=ReceiverBindings(['Sample.C'],external_types=types)
        bindings.classes.add('Sample.C');aliases=bindings.aliases(tree,raw,codec)
        pending=[tree.root_node]
        while pending:
            node=pending.pop()
            if node.type=='invocation_expression':
                method=node.parent
                while method and method.type!='method_declaration':method=method.parent
                selected=bind_external_invocation(node,method,'Sample.C',raw,codec,bindings,aliases,ChainCatalog(catalog))
                if selected:return selected
            pending.extend(reversed(node.named_children))
        return None

    def test_exact_nested_receiver_and_direct_class_arg(self):
        types,catalog=self.model()
        self.assertEqual(self.bind('h.Value.Add(arg);',types,catalog)['MetadataName'],'Add')
        for body in ('h.Value.Add(null);','h.Value.Add(unknown);','h.Value.Add(other);',
                     'h.Value.Add((Example.Outer)other);','h.Value.Add(item:arg);','h.Value.Add(ref arg);',
                     'h.Value.Add(arg,arg);','h.Unknown.Add(arg);','h.Value?.Add(arg);',
                     'var inferred=arg; h.Value.Add(inferred);'):
            with self.subTest(body=body):self.assertIsNone(self.bind(body,types,catalog))
        for mutate in (
                lambda c:c.update(NestedMethods=False),
                lambda c:c['Members'][0].pop('ReturnTypeIdentity'),
                lambda c:c['Members'][1].update(DeclaringNestedTypeToken=0x02000009),
                lambda c:c['Members'][1].update(RequiredParameters=False),
                lambda c:c['Members'].append(copy.deepcopy(c['Members'][1]))):
            guarded=copy.deepcopy(catalog);mutate(guarded)
            self.assertIsNone(self.bind('h.Value.Add(arg);',types,guarded))

    def test_exact_class_base_path_and_wrong_assembly_abstain(self):
        types,catalog=self.model();formal=catalog['Members'][1]['NominalParameterIdentity']
        bindings=ReceiverBindings(['Sample.C'],external_types=types)
        root={'AssemblyIdentity':formal['AssemblyIdentity'],'ModuleMvid':formal['ModuleMvid'],
              'ReferenceSha256':formal['DefiningReference']['Sha256'],'DeclaredNames':[],'Base':None}
        child={**root,'Base':{'MetadataOwner':'Example.Outer','AssemblyIdentity':root['AssemblyIdentity'],'SameModule':True}}
        catalog['Hierarchy']={'Format':'ExternalClassHierarchy/v1','Owners':{'Example.Outer':root,'Example.Other':child},
                              'BlockedOwners':[],'ForwardedOwners':[],'Names':['Add']}
        self.assertTrue(exact_class_conversion('Example.Other',formal,bindings,ChainCatalog(catalog)))
        child['Base']['AssemblyIdentity']='Wrong, Version=1.0.0.0'
        self.assertFalse(exact_class_conversion('Example.Other',formal,bindings,ChainCatalog(catalog)))
        child['Base']['AssemblyIdentity']=root['AssemblyIdentity']
        catalog['Hierarchy']['BlockedOwners']=['Example.Other']
        self.assertFalse(exact_class_conversion('Example.Other',formal,bindings,ChainCatalog(catalog)))

    def test_catalog_and_comparator_nested_method_proof_guards(self):
        _,catalog=self.model()
        module=runpy.run_path(str(Path(__file__).parent/'tools/compare-external-member-usage.py'))
        validate=module['validate_nested_method']
        refs={module['reference_key'](row,row['DefiningReference']) for row in catalog['References']}
        validate(catalog['Members'][1],catalog,refs)
        for mutate in (
                lambda c:c.update(NestedMethods=False),
                lambda c:c['Members'][1].update(DocumentationId='M:Example.Outer+Payload.Add(Example.Outer)'),
                lambda c:c['Members'][1].update(EnclosingTypeTokens=[]),
                lambda c:c['Members'][1]['NominalParameterIdentity'].update(MetadataToken=0x06000001),
                lambda c:c['Members'][1]['NominalParameterIdentity'].update(DefiningReference={
                    **c['Members'][1]['NominalParameterIdentity']['DefiningReference'],'Sha256':'f'*64})):
            guarded=copy.deepcopy(catalog);mutate(guarded)
            with self.assertRaises(ValueError):validate_catalog(guarded)
            with self.assertRaises(ValueError):validate(guarded['Members'][1],guarded,refs)

    def test_real_net9_complete_single_method_group_when_supplied(self):
        lib=os.environ.get('XANY_NESTED_METHOD_NET9_LIBRARY')
        runtime=os.environ.get('XANY_NESTED_METHOD_NET9_RUNTIME')
        if not lib or not runtime:return
        items=[{'FullPath':lib},{'FullPath':runtime}]
        req={'Example.Holder':['Values','AmbiguousValues'],'Example.Holder+Bag':['Add'],
             'Example.Holder+AmbiguousBag':['Add']}
        catalog=external_member_catalog(items,Path('Fixture.csproj'),req,nominal_properties=True,nested_methods=True)
        validate_catalog(catalog)
        methods=[row for row in catalog['Members'] if row['Kind']=='Method']
        self.assertEqual(len(methods),1)
        self.assertEqual(methods[0]['DocumentationId'],'M:Example.Holder.Bag.Add(Example.Item)')
        self.assertEqual([r['MetadataOwner'] for r in catalog['Unresolved']],['Example.Holder+AmbiguousBag'])
        default=external_member_catalog(items,Path('Fixture.csproj'),req,nominal_properties=True)
        self.assertFalse(any(row['Kind']=='Method' for row in default['Members']))


if __name__=='__main__':unittest.main()
