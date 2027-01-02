"""Complete ResourceManager overload catalog and same-owner static value guards."""
import copy
import os
from pathlib import Path
import unittest
from csharp_external_catalog import external_member_catalog
from csharp_external_method_binding import bind_external_invocation, bind_external_scalar_method
from csharp_external_resource_lookup import (complete_resource_group, resource_row_shape,
    exact_own_static_value, bind_resource_invocation, OWNER, METHOD, CULTURE, STRING)
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source

class ResourceLookupTests(unittest.TestCase):
    def rows(self):
        ref={'DefiningReference':{'FileName':'Core.dll','Sha256':'a'*64,'Aliases':['global'],'EmbedInteropTypes':False},
            'ModuleMvid':'00000000-0000-0000-0000-000000000001','AssemblyIdentity':'Core'}
        common=dict(ref,MetadataOwner=OWNER,MetadataName=METHOD,Kind='Method',Attribution='exact',
            IsStatic=False,RequiredParameters=True,ReturnType='System.Object',ResourceObjectGroup=True)
        one=dict(common,MetadataToken=0x06000001,ParameterTypes=[STRING],
                 DocumentationId='M:'+OWNER+'.'+METHOD+'('+STRING+')')
        two=dict(common,MetadataToken=0x06000002,ParameterTypes=[STRING,CULTURE],
                 DocumentationId='M:'+OWNER+'.'+METHOD+'('+STRING+','+CULTURE+')',
                 CultureTypeIdentity=dict(ref,MetadataOwner=CULTURE,MetadataToken=0x02000001,
                                          TypeKind='class',Attribution='exact'))
        return [one,two]

    def test_complete_group_retains_exact_formal(self):
        rows=self.rows()
        self.assertTrue(complete_resource_group(rows))
        class Catalog:
            def members(self,owner,name):return rows
        self.assertEqual(bind_external_scalar_method(Catalog(),OWNER,METHOD,[STRING]),rows[0])
        self.assertIsNone(bind_external_scalar_method(Catalog(),OWNER,METHOD,[STRING,CULTURE]))
        for mutation in (lambda r:r.pop(),lambda r:r.append(copy.deepcopy(r[0])),
                         lambda r:r[1].pop('CultureTypeIdentity'),
                         lambda r:r[1]['CultureTypeIdentity'].update(MetadataOwner='Other.Culture'),
                         lambda r:r[1]['CultureTypeIdentity'].update(ModuleMvid='different'),
                         lambda r:r[1].update(IsStatic=True),
                         lambda r:r[1].update(RequiredParameters=False)):
            changed=copy.deepcopy(rows);mutation(changed)
            self.assertFalse(complete_resource_group(changed))

    def lex(self,body='return rm.GetObject("x",culture);',params='',static=True,entry=True):
        raw=f'class C {{ {"static" if static else ""} object Read({params}) {{ {body} }} }}'.encode()
        codec,tree=parse_source(raw)
        bindings=ReceiverBindings(['C'],external_types={OWNER:('class',(),frozenset()),
            CULTURE:('class',(),frozenset()),STRING:('class',(),frozenset())})
        bindings.classes.add('C')
        bindings.external_source_class_names={'C':frozenset({'rm','culture','Read'})}
        if entry:
            bindings.scalar_members[('C','rm')]=('@external::'+OWNER,True,True,False,False,False)
            bindings.scalar_members[('C','culture')]=('@external::'+CULTURE,True,True,False,False,False)
        aliases=bindings.aliases(tree,raw,codec);stack=[tree.root_node];method=node=None
        while stack:
            current=stack.pop()
            if current.type=='method_declaration':method=current
            if current.type=='invocation_expression':node=current
            stack.extend(current.named_children)
        receiver=node.child_by_field_name('function').child_by_field_name('expression')
        return node,receiver,method,'C',raw,codec,bindings,aliases

    def test_static_owner_and_nominal_key_guards(self):
        rows=self.rows()
        class Catalog:
            catalog={'NominalProperties':True}
            def members(self,owner,name):return rows if (owner,name)==(OWNER,METHOD) else []
        for body,selected in [('return rm.GetObject("x",culture);',rows[1]),
                              ('return rm.GetObject("x");',rows[0]),
                              ('return rm.GetObject("x",null);',None),
                              ('return rm.GetObject("x",unknown);',None),
                              ('int rm=0; return rm.GetObject("x",culture);',None),
                              ('int culture=0; return rm.GetObject("x",culture);',None)]:
            with self.subTest(body=body):
                self.assertEqual(bind_resource_invocation(*self.lex(body),Catalog()),selected)
        self.assertIsNone(bind_resource_invocation(*self.lex(static=False),Catalog()))
        self.assertIsNone(bind_resource_invocation(*self.lex(entry=False),Catalog()))

    def test_genuine_group_when_refs_supplied(self):
        for name in ('XANY_RESOURCE_NET48_REFERENCE','XANY_RESOURCE_NET9_REFERENCE'):
            path=os.environ.get(name)
            if not path:continue
            with self.subTest(name=name):
                c=external_member_catalog([{'FullPath':str(Path(path).resolve())}],Path('Fixture.csproj'),
                    {OWNER:[METHOD]},nominal_properties=True,resolve_forwarders=True)
                self.assertFalse(c['Unresolved'])
                self.assertTrue(complete_resource_group(c['Members']))
                from csharp_external_usage import validate_catalog
                validate_catalog(c)
                bad=copy.deepcopy(c); bad['Members'].pop()
                with self.assertRaises(ValueError):validate_catalog(bad)
                bad=copy.deepcopy(c)
                formal=next(r['CultureTypeIdentity'] for r in bad['Members'] if 'CultureTypeIdentity' in r)
                formal['DefiningReference']={**formal['DefiningReference'],'Sha256':'f'*64}
                with self.assertRaises(ValueError):validate_catalog(bad)

if __name__=='__main__':unittest.main()
