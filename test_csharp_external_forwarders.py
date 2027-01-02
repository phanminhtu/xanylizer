"""Opt-in graph resolution guard tests; no .NET runtime required."""
import copy
from pathlib import Path
import tempfile
import unittest
import uuid

from csharp_assembly_types import assembly_types
from csharp_external_catalog import external_member_catalog
from csharp_external_forwarders import resolve_forwarded_owner
from test_csharp_external_catalog import fixture


OWNER='Example.Thing'


def node(i,name,version='1.0.0.0',forward=None,defined=False,aliases=None,embed=False):
    identity={'name':name,'version':version,'culture':'neutral',
              'public_key_token':'0123456789abcdef','flags':1,'module_mvid':str(uuid.UUID(int=i))}
    reference={'DefiningReference':{'FileName':name+'.dll','Sha256':f'{i:064x}',
              'Aliases':aliases or ['global'],'EmbedInteropTypes':embed},
              'AssemblyIdentity':f'{name}, Version={version}, Culture=neutral, PublicKeyToken=0123456789abcdef',
              'ModuleMvid':identity['module_mvid']}
    payload={'assembly':identity,'defined':{OWNER:{'Read':[{'kind':'method'}]}} if defined else {},
             'forwarded':[OWNER] if forward is not None else [],
             'forwarded_targets':{OWNER:forward} if forward is not None else {}}
    return reference,payload


class ExternalForwarderTests(unittest.TestCase):
    def test_complete_multiple_facades_converge_on_one_exact_definition(self):
        real=node(1,'Concrete',defined=True)
        inner=node(2,'Inner',forward=real[1]['assembly'])
        outer=node(3,'Outer',forward=inner[1]['assembly'])
        resolved,reason=resolve_forwarded_owner([outer,real,inner],OWNER)
        self.assertIsNone(reason)
        ref,groups,proof=resolved
        self.assertEqual(ref,real[0])
        self.assertEqual(groups,real[1]['defined'][OWNER])
        self.assertEqual(proof['ForwardedVia'],sorted([inner[0]['AssemblyIdentity'],outer[0]['AssemblyIdentity']]))
        self.assertEqual(proof['ForwardingChains'],[[inner[0],real[0]],[outer[0],inner[0],real[0]]])

    def test_unknown_ambiguous_cycle_version_alias_and_conflict_abstain(self):
        real=node(1,'Concrete',defined=True)
        facade=node(2,'Facade',forward=real[1]['assembly'])
        for changed in (
                [facade], [real,facade,node(3,'Concrete',defined=False)],
                [real,facade,node(3,'Concrete',version='2.0.0.0')],
                [real,node(2,'Facade',forward={**real[1]['assembly'],'version':'0.0.0.0'})],
                [real,node(2,'Facade',forward={**real[1]['assembly'],'public_key_token':'ffffffffffffffff'})],
                [real,node(2,'Facade',forward={**real[1]['assembly'],'flags':0x100})],
                [real,node(2,'Facade',forward=real[1]['assembly'],aliases=['global','alias'])],
                [real,node(2,'Facade',forward=real[1]['assembly'],embed=True)],
                [real,node(2,'Facade',forward=real[1]['assembly'],defined=True)],
                [real,node(2,'Facade',forward=node(3,'Missing')[1]['assembly'])]):
            with self.subTest(changed=changed):
                self.assertIsNone(resolve_forwarded_owner(changed,OWNER)[0])
        self.assertIsNone(resolve_forwarded_owner([real,facade],OWNER,alias_only=True)[0])
        broken=copy.deepcopy(facade)
        broken[1]['forwarded_targets'][OWNER]=None
        self.assertIsNone(resolve_forwarded_owner([real,broken],OWNER)[0])
        a=node(2,'A',forward=node(3,'B')[1]['assembly'])
        b=node(3,'B',forward=a[1]['assembly'])
        self.assertIsNone(resolve_forwarded_owner([real,a,b],OWNER)[0])

    def test_framework_zero_version_requires_exact_independent_witness(self):
        def identities(ref, token):
            reference,payload=ref
            payload['assembly']['public_key_token']=token
            reference['AssemblyIdentity']=reference['AssemblyIdentity'].replace('0123456789abcdef',token)
            return ref
        runtime=identities(node(1,'System.Runtime',version='9.0.0.0',defined=True),'b03f5f7f11d50a3a')
        witness=identities(node(2,'netstandard',version='2.1.0.0',forward=runtime[1]['assembly']),'cc7b13ffcd2ddd51')
        zero={**runtime[1]['assembly'],'version':'0.0.0.0'}
        facade=identities(node(3,'mscorlib',version='4.0.0.0',forward=zero),'b77a5c561934e089')
        inputs=[runtime,witness,facade]
        result,reason=resolve_forwarded_owner(inputs,OWNER)
        self.assertIsNone(reason)
        self.assertEqual(result[0],runtime[0])
        self.assertEqual(len(result[2]['ForwardingChains']),2)
        bad_cases=[
            [runtime,facade],
            [runtime,witness,facade,node(4,'System.Runtime',version='8.0.0.0')],
            [runtime,witness,identities(node(3,'mscorlib',version='4.0.0.0',
                forward={**zero,'version':'8.0.0.0'}),'b77a5c561934e089')],
            [runtime,witness,identities(node(3,'mscorlib',version='4.0.0.0',
                forward={**zero,'public_key_token':'ffffffffffffffff'}),'b77a5c561934e089')],
            [runtime,witness,node(3,'UnknownFacade',version='4.0.0.0',forward=zero)],
            [runtime,identities(node(2,'netstandard',version='2.1.0.0',
                forward=zero),'cc7b13ffcd2ddd51'),facade],
            [runtime,identities(node(2,'netstandard',version='2.1.0.0',
                forward=runtime[1]['assembly'],aliases=['global','alias']),'cc7b13ffcd2ddd51'),facade],
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad):
                self.assertIsNone(resolve_forwarded_owner(bad,OWNER)[0])

    def test_system_component_facade_zero_version_requires_exact_witness(self):
        def with_token(ref,token):
            reference,payload=ref
            payload['assembly']['public_key_token']=token
            reference['AssemblyIdentity']=reference['AssemblyIdentity'].replace('0123456789abcdef',token)
            return ref
        target=with_token(node(1,'System.ComponentModel.TypeConverter',version='9.0.0.0',defined=True),'b03f5f7f11d50a3a')
        zero={**target[1]['assembly'],'version':'0.0.0.0'}
        facade=with_token(node(2,'System',version='4.0.0.0',forward=zero),'b77a5c561934e089')
        witness=with_token(node(3,'netstandard',version='2.1.0.0',forward=target[1]['assembly']),'cc7b13ffcd2ddd51')
        selected,reason=resolve_forwarded_owner([target,facade,witness],OWNER)
        self.assertIsNone(reason)
        self.assertEqual(selected[0],target[0])
        self.assertIsNone(resolve_forwarded_owner([target,facade],OWNER)[0])
        wrong=with_token(node(4,'System',version='4.0.0.0',forward={**zero,'name':'System.Runtime'}),'b77a5c561934e089')
        self.assertIsNone(resolve_forwarded_owner([target,wrong,witness],OWNER)[0])

    def test_default_forwarder_blocker_and_malformed_export_decoder(self):
        forward=assembly_types(fixture(forward=True),identity_requests={OWNER:{'Read'}},identity_forwarders=True)
        self.assertEqual(forward['forwarded_targets'],{OWNER:None})
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'Real.dll').write_bytes(fixture(assembly='Real'))
            (root/'Facade.dll').write_bytes(fixture(assembly='Facade',forward=True))
            items=[{'Identity':'Real.dll'},{'Identity':'Facade.dll'}]
            default=external_member_catalog(items,root/'A.csproj',{OWNER:{'Read'}})
            optin=external_member_catalog(items,root/'A.csproj',{OWNER:{'Read'}},resolve_forwarders=True)
            self.assertEqual(default['Unresolved'][0]['Reason'],'forwarded_owner')
            self.assertEqual(optin['Unresolved'][0]['Reason'],'forwarding_unsupported_export')
            self.assertEqual(default['Members'],[])
            self.assertEqual(optin['Members'],[])


if __name__=='__main__':
    unittest.main()
