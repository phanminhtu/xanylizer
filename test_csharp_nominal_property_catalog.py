"""Opt-in exact nominal property TypeDefOrRef and accessor evidence."""
import copy
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
import uuid

from csharp_assembly_types import reference_types
from csharp_external_catalog import external_member_catalog
from test_csharp_external_property_binding import collect


def nominal_fixture(assembly='Holder', scope_assembly='PayloadLib', version=1,
                    definition=False, same_module=False, bad_accessor=False, forward=False, forward_target=None,
                    nested=False, nested_public=True, generic_parent=False, invalid_nested_scope=False):
    strings, blobs = bytearray(b'\0'), bytearray(b'\0')
    def string(text):
        start = len(strings); strings.extend(text.encode()+b'\0'); return start
    def blob(value):
        start = len(blobs); blobs.extend(bytes([len(value)])+value); return start
    module, asm, ns, holder, payload, prop, getter, setter, param, scope = map(
        string, ('Tiny.dll', assembly, 'Example', 'Holder', 'Payload', 'Value', 'get_Value', 'set_Value', 'value', scope_assembly))
    typedef = lambda flags,name,namespace,start: struct.pack('<IHHHHH',flags,name,namespace,0,1,start)
    rows={0:[struct.pack('<HHHHH',0,module,1,0,0)],
          2:[typedef(0,string('<Module>'),0,1)],
          32:[struct.pack('<IHHHHIHHH',0x8004,1,0,0,0,0,0,asm,0)]}
    if forward:
        rows[39]=[struct.pack('<IIHHH',0x00200001,0,payload,ns,5 if forward_target else 0)]
        if forward_target:
            rows[35]=[struct.pack('<HHHHIHHHH',version,0,0,0,0,0,string(forward_target),0,0)]
    elif definition:
        if nested:
            rows[2].append(typedef(1,string('Outer'),ns,1))
            rows[2].append(typedef(2 if nested_public else 3,payload,0,1))
            rows[41]=[struct.pack('<HH',3,2)]
            if generic_parent:
                rows[42]=[struct.pack('<HHHH',0,0,4,string('T'))]
        else:
            rows[2].append(typedef(1,payload,ns,1))
    else:
        rows[2].append(typedef(1,holder,ns,1))
        if same_module:
            if nested:
                rows[2].append(typedef(1,string('Outer'),ns,3))
                rows[2].append(typedef(2 if nested_public else 3,payload,0,3))
                rows[41]=[struct.pack('<HH',4,3)]
                encoded=16
            else:
                rows[2].append(typedef(1,payload,ns,3))
                encoded=12 # TypeDef row3
        else:
            if nested:
                rows[1]=[struct.pack('<HHH',6,string('Outer'),ns),
                         struct.pack('<HHH',11 if invalid_nested_scope else 7,payload,0)]
                encoded=9 # TypeRef row2 scoped to TypeRef row1
            else:
                rows[1]=[struct.pack('<HHH',6,payload,ns)] # TypeRef AssemblyRef row1
                encoded=5 # TypeRef row1
            rows[35]=[struct.pack('<HHHHIHHHH',version,0,0,0,0,0,scope,0,0)]
        result=bytes((0x12,encoded))
        get_sig=blob(b'\x20\x00'+(b'\x08' if bad_accessor else result))
        set_sig=blob(b'\x20\x01\x01'+result)
        prop_sig=blob(b'\x28\x00'+result)
        rows[6]=[struct.pack('<IHHHHH',0,0,0x806,getter,get_sig,1),
                 struct.pack('<IHHHHH',0,0,0x806,setter,set_sig,1)]
        rows[8]=[struct.pack('<HHH',0,1,param)]
        rows[21]=[struct.pack('<HH',2,1)]
        rows[23]=[struct.pack('<HHH',0,prop,prop_sig)]
        rows[24]=[struct.pack('<HHH',2,1,3),struct.pack('<HHH',1,2,3)]
    valid=sum(1<<t for t in rows)
    table=bytearray(struct.pack('<IBBBBQQ',0,2,0,0,1,valid,0))
    for t in sorted(rows):table.extend(struct.pack('<I',len(rows[t])))
    for t in sorted(rows):
        for row in rows[t]:table.extend(row)
    version_bytes=b'v4.0.30319\0\0'
    header=bytearray(b'BSJB'+struct.pack('<HHII',1,1,0,len(version_bytes))+version_bytes)
    streams=[(b'#~\0\0',table),(b'#Strings\0\0\0\0',strings),(b'#Blob\0\0\0',blobs),
             (b'#GUID\0\0\0',uuid.uuid5(uuid.NAMESPACE_DNS,assembly).bytes_le)]
    header.extend(struct.pack('<HH',0,len(streams)))
    start=len(header)+sum(8+len(name) for name,_ in streams)
    for name, data in streams:
        header.extend(struct.pack('<II',start,len(data))+name);start+=len(data)
    metadata=header+b''.join(data for _,data in streams)
    data=bytearray(0x400+len(metadata));data[:2]=b'MZ'
    struct.pack_into('<I',data,0x3c,0x80);data[0x80:0x84]=b'PE\0\0'
    struct.pack_into('<HH',data,0x84,0x14c,1);struct.pack_into('<H',data,0x94,224)
    struct.pack_into('<H',data,0x98,0x10b);struct.pack_into('<I',data,0x98+92,16)
    struct.pack_into('<II',data,0x98+96+14*8,0x2000,72)
    struct.pack_into('<IIII',data,0x98+224+8,len(data)-0x200,0x2000,len(data)-0x200,0x200)
    struct.pack_into('<II',data,0x208,0x2200,len(metadata));data[0x400:]=metadata
    return bytes(data)


class CatalogAdapter:
    def __init__(self,catalog): self.catalog=catalog
    def members(self,owner,name,kind=None):
        return tuple(row for row in self.catalog['Members'] if row['MetadataOwner']==owner and
                     row['MetadataName']==name and (not kind or row['Kind']==kind))


class NominalPropertyCatalogTests(unittest.TestCase):
    def catalog(self,*fixtures,nominal=True,forwarders=False):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);items=[]
            for i,data in enumerate(fixtures):
                path=root/f'tiny{i}.dll';path.write_bytes(data);items.append({'FullPath':str(path)})
            return external_member_catalog(items,root/'Fixture.csproj',
                {'Example.Holder':['Value']},nominal_properties=nominal,resolve_forwarders=forwarders)

    def test_exact_same_module_and_assembly_ref_types(self):
        for fixtures, token in (((nominal_fixture(same_module=True),),0x02000003),
                                ((nominal_fixture(),nominal_fixture('PayloadLib',definition=True)),0x02000002)):
            result=self.catalog(*fixtures)
            self.assertEqual(len(result['Members']),1)
            row=result['Members'][0]
            self.assertEqual(row['ReturnType'],'Example.Payload')
            self.assertEqual(row['ReturnTypeIdentity']['MetadataToken'],token)
            self.assertTrue(row['SetterIsPublic'])
            self.assertFalse(self.catalog(*fixtures,nominal=False)['Members'])

    def test_missing_ambiguous_forwarded_wrong_version_and_accessor_abstain(self):
        target=nominal_fixture('PayloadLib',definition=True)
        for fixtures in ((nominal_fixture(),),
                         (nominal_fixture(version=2),target),
                         (nominal_fixture(),target,nominal_fixture('Other',definition=True)),
                         (nominal_fixture(),target,nominal_fixture('Facade',forward=True)),
                         (nominal_fixture(bad_accessor=True),target)):
            with self.subTest(count=len(fixtures)):
                self.assertFalse(self.catalog(*fixtures)['Members'])

    def test_signature_scope_exact_forwarded_type(self):
        target=nominal_fixture('PayloadLib',definition=True)
        facade=nominal_fixture('Facade',forward=True,forward_target='PayloadLib')
        outer=nominal_fixture('Outer',forward=True,forward_target='Facade')
        holder=nominal_fixture(scope_assembly='Outer')
        self.assertFalse(self.catalog(holder,target,facade,outer)['Members'])
        result=self.catalog(holder,target,facade,outer,forwarders=True)
        self.assertEqual(len(result['Members']),1)
        identity=result['Members'][0]['ReturnTypeIdentity']
        self.assertTrue(identity['AssemblyIdentity'].startswith('PayloadLib,'))
        self.assertEqual(len(identity['ForwardingChains']),2)
        self.assertEqual(sorted(len(path) for path in identity['ForwardingChains']),[2,3])
        for fixtures in (
                (holder,target,facade), # no AssemblyRef target
                (nominal_fixture(scope_assembly='Missing'),target,facade,outer),
                (holder,target,facade,outer,nominal_fixture('Wrong',forward=True,forward_target='Missing')),
                (holder,target,facade,nominal_fixture('Outer',version=0,forward=True,forward_target='Facade')),
                (holder,target,facade,outer,nominal_fixture('Other',definition=True)),
                (holder,target,nominal_fixture('Facade',forward=True),outer)):
            with self.subTest(count=len(fixtures)):
                self.assertFalse(self.catalog(*fixtures,forwarders=True)['Members'])

    def test_real_net48_forwarded_nominal_properties_when_supplied(self):
        folder=os.environ.get('XANY_NOMINAL_FORWARD_NET48_ORACLE_DIR')
        roots=os.environ.get('XANY_NOMINAL_FORWARD_NET48_REFERENCE_DIRS')
        if not folder or not roots:return
        directory=Path(folder)
        oracle=json.loads((directory/'analysis-out/external-member-oracle.json').read_text())
        paths=[]
        for row in oracle['ReferenceInputs']:
            ref=row['File']
            matches=[root/ref['FileName'] for root in map(Path,roots.split(os.pathsep))
                     if (root/ref['FileName']).is_file() and
                     hashlib.sha256((root/ref['FileName']).read_bytes()).hexdigest()==ref['Sha256']]
            self.assertEqual(len(matches),1,ref['FileName'])
            paths.append(matches[0])
        self.assertIn('netstandard.dll',[p.name for p in paths])
        items=[{'FullPath':str(path)} for path in paths]
        requests={'System.Windows.Forms.Control':['Size','Location'],
                  'Infragistics.Win.Appearance':['BackColor']}
        types,_=reference_types(items,directory/'Fixture.csproj',{'Size','Location','BackColor'})
        default=external_member_catalog(items,directory/'Fixture.csproj',requests,nominal_properties=True)
        self.assertFalse(default['Members'])
        catalog=external_member_catalog(items,directory/'Fixture.csproj',requests,nominal_properties=True,
                                        resolve_forwarders=True)
        self.assertFalse(catalog['Unresolved'])
        self.assertEqual(len(catalog['Members']),3)
        for row in catalog['Members']:
            self.assertTrue(any(identity.startswith('netstandard,') for identity in
                                row['ReturnTypeIdentity']['ForwardedVia']))
        actual=collect((directory/'Case.cs').read_bytes(),types,CatalogAdapter(catalog))
        def key(row):
            return (row['DefiningReference']['Sha256'],row['ModuleMvid'],row['MetadataToken'],
                    row['Kind'],row['MetadataOwner'],row['DocumentationId'])
        expected={(p['Line'],p['Column'],p['Operation'],key(oracle['Targets'][p['TargetId']]))
                  for p in oracle['Positions'] if p['File']=='Case.cs' and
                  oracle['Targets'][p['TargetId']]['MetadataOwner'] in requests and
                  oracle['Targets'][p['TargetId']]['MetadataName'] in requests[oracle['Targets'][p['TargetId']]['MetadataOwner']]}
        self.assertEqual(len(expected),6)
        self.assertEqual({(line,col,op,key(row)) for line,col,row,op in actual},expected)

    def test_real_nominal_properties_and_oracle_when_supplied(self):
        for target in ('NET9','NET48'):
            paths=os.environ.get('XANY_NOMINAL_'+target+'_REFERENCES')
            if not paths:continue
            items=[{'FullPath':p} for p in paths.split(os.pathsep)]
            owner= 'System.Drawing.Rectangle' if target=='NET9' else 'System.Windows.Forms.Control'
            requests={owner:['Size','Location']}
            if target=='NET48' and any('Infragistics4.Win.v22.2.dll' in p for p in paths.split(os.pathsep)):
                requests['Infragistics.Win.Appearance']=['BackColor']
            types,_=reference_types(items,Path('Fixture.csproj'),{'Size','Location','BackColor'})
            catalog=external_member_catalog(items,Path('Fixture.csproj'),requests,nominal_properties=True)
            self.assertEqual(len(catalog['Members']),sum(len(v) for v in requests.values()))
            self.assertTrue(all(r['ReturnTypeIdentity']['TypeKind']=='struct' and r['SetterIsPublic'] for r in catalog['Members']))
            self.assertFalse(external_member_catalog(items,Path('Fixture.csproj'),requests)['Members'])
            folder=os.environ.get('XANY_NOMINAL_'+target+'_ORACLE_DIR')
            if not folder:continue
            directory=Path(folder)
            source=(directory/'Case.cs').read_bytes()
            oracle=json.loads((directory/'analysis-out/external-member-oracle.json').read_text())
            actual=collect(source,types,CatalogAdapter(catalog))
            def key(row):
                return (row['DefiningReference']['Sha256'],row['ModuleMvid'],row['MetadataToken'],
                        row['Kind'],row['MetadataOwner'],row['DocumentationId'])
            expected={(p['Line'],p['Column'],p['Operation'],key(oracle['Targets'][p['TargetId']]))
                for p in oracle['Positions'] if p['File']=='Case.cs' and
                oracle['Targets'][p['TargetId']]['MetadataOwner'] in requests and
                oracle['Targets'][p['TargetId']]['MetadataName'] in requests[oracle['Targets'][p['TargetId']]['MetadataOwner']]}
            self.assertEqual({(line,col,op,key(row)) for line,col,row,op in actual},expected)
            invalid=copy.deepcopy(catalog)
            invalid['Members'][0]['ReturnTypeIdentity']=copy.deepcopy(invalid['Members'][0]['ReturnTypeIdentity'])
            invalid['Members'][0]['ReturnTypeIdentity']['DefiningReference']['Sha256']='0'*64
            guarded=collect(source,types,CatalogAdapter(invalid))
            self.assertLess(len(guarded),len(actual))


if __name__=='__main__':
    unittest.main()
