"""Bounded metadata class ancestry proof; no .NET runtime required for guards."""
import copy
from pathlib import Path
import struct
import tempfile
import unittest
import uuid

from csharp_external_catalog import external_member_catalog
from csharp_external_inherited import ExternalPropertyHierarchy


def fixture(assembly='Base', defect=None, method_group=False):
    strings, blobs = bytearray(b'\0'), bytearray(b'\0')
    def string(value):
        if not value:return 0
        pos=len(strings); strings.extend(value.encode()+b'\0'); return pos
    def blob(value):
        pos=len(blobs); blobs.extend(bytes([len(value)])+value); return pos
    ns=string('Vendor')
    def typ(name,flags,base,fields,methods):
        return struct.pack('<IHHHHH',flags,string(name),ns,base,fields,methods)
    def meth(name,flags,sig,start=1):
        return struct.pack('<IHHHHH',0,0,flags,string(name),blob(sig),start)
    rows={0:[struct.pack('<HHHHH',0,string(assembly+'.dll'),1,0,0)],
          2:[struct.pack('<IHHHHH',0,string('<Module>'),0,0,1,1)],
          32:[struct.pack('<IHHHHIHHH',0x8004,1,0,0,0,0,0,string(assembly),0)]}
    if defect == 'forwarded':
        rows[39]=[struct.pack('<IIHHH',0x00200001,0,string('Widget'),ns,0)]
    elif assembly=='Base' or defect=='duplicate_base':
        rows[2].extend((typ('Widget',1,0,1,1),typ('LocalLeaf',1,8,1,3)))
        rows[6]=[meth('get_Name',0x806,b'\x20\x00\x0e'),meth('set_Name',0x806,b'\x20\x01\x01\x0e')]
        rows[21]=[struct.pack('<HH',2,1)]
        rows[23]=[struct.pack('<HHH',0,string('Name'),blob(b'\x28\x00\x0e'))]
        rows[24]=[struct.pack('<HHH',2,1,3),struct.pack('<HHH',1,2,3)]
        if method_group:
            # Replace property with two fixed scalar ordinary methods.
            rows[6]=[meth('Visit',6,b'\x20\x00\x01'),meth('Visit',6,b'\x20\x01\x01\x02')]
            rows[8]=[struct.pack('<HHH',0,1,string('condition'))]
            del rows[21]; del rows[23]; del rows[24]
    else:
        rows[1]=[struct.pack('<HHH',6,string('Widget'),ns)] # AssemblyRef row1, TypeRef row1
        rows[35]=[struct.pack('<HHHHIHHHH',2 if defect=='wrong_version' else 1,0,0,0,
            0x100 if defect=='retargetable' else 0,0,string('Base'),0,0)]
        rows[2].append(typ('RemoteLeaf',1,5,1,1))
        if defect=='private_method':
            rows[6]=[meth('Name',1,b'\x20\x00\x0e')]
        elif defect=='field':
            rows[4]=[struct.pack('<HHH',6,string('Name'),blob(b'\x06\x08'))]
        elif defect=='orphan_accessor':
            rows[6]=[meth('get_Name',0x806,b'\x20\x00\x0e')]
        elif defect=='override':
            rows[6]=[meth('get_Name',0x806,b'\x20\x00\x0e')]
            rows[21]=[struct.pack('<HH',2,1)]
            rows[23]=[struct.pack('<HHH',0,string('Name'),blob(b'\x28\x00\x0e'))]
            rows[24]=[struct.pack('<HHH',2,1,3)]
        if method_group and defect in ('private_method','field','override','static_method','optional_method'):
            for table in (4,6,8,21,23,24):
                rows.pop(table,None)
            if defect=='field':
                rows[4]=[struct.pack('<HHH',6,string('Visit'),blob(b'\x06\x08'))]
            elif defect=='static_method':
                rows[6]=[meth('Visit',0x16,b'\x00\x00\x01')]
            elif defect=='optional_method':
                rows[6]=[meth('Visit',6,b'\x20\x01\x01\x02')]
                rows[8]=[struct.pack('<HHH',0x10,1,string('condition'))]
            else:
                rows[6]=[meth('Visit',1 if defect=='private_method' else 6,b'\x20\x00\x01')]
    tables=bytearray(struct.pack('<IBBBBQQ',0,2,0,0,1,sum(1<<tag for tag in rows),0))
    for tag in sorted(rows):tables.extend(struct.pack('<I',len(rows[tag])))
    for tag in sorted(rows):tables.extend(b''.join(rows[tag]))
    mvid=uuid.uuid5(uuid.NAMESPACE_DNS,assembly+str(defect)).bytes_le
    version=b'v4.0.30319\0\0'
    header=bytearray(b'BSJB'+struct.pack('<HHII',1,1,0,len(version))+version)
    streams=[(b'#~\0\0',tables),(b'#Strings\0\0\0\0',strings),(b'#Blob\0\0\0',blobs),(b'#GUID\0\0\0',mvid)]
    header.extend(struct.pack('<HH',0,len(streams)))
    start=len(header)+sum(8+len(name) for name,_ in streams)
    for name,data in streams:
        header.extend(struct.pack('<II',start,len(data))+name);start+=len(data)
    metadata=header+b''.join(data for _,data in streams)
    data=bytearray(0x400+len(metadata));data[:2]=b'MZ'
    struct.pack_into('<I',data,0x3c,0x80);data[0x80:0x84]=b'PE\0\0'
    struct.pack_into('<HH',data,0x84,0x14c,1);struct.pack_into('<H',data,0x94,224)
    struct.pack_into('<I',data,0x98,0x10b);struct.pack_into('<I',data,0x98+92,16)
    struct.pack_into('<II',data,0x98+96+14*8,0x2000,72)
    struct.pack_into('<IIII',data,0x98+224+8,len(data)-0x200,0x2000,len(data)-0x200,0x200)
    struct.pack_into('<II',data,0x208,0x2200,len(metadata));data[0x400:]=metadata
    return bytes(data)


class ExternalInheritedPropertyTests(unittest.TestCase):
    def catalog(self,*fixtures,enabled=True,requests=None):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            items=[]
            for i,data in enumerate(fixtures):
                path=root/f'tiny{i}.dll';path.write_bytes(data)
                items.append({'FullPath':str(path)})
            return external_member_catalog(items,root/'Fixture.csproj',requests or {'Vendor.Widget':['Name']},
                                            inheritance_names=sorted({name for names in (requests or {'Vendor.Widget':['Name']}).values() for name in names}) if enabled else ())

    def test_local_and_exact_assembly_ref_base(self):
        catalog=self.catalog(fixture(),fixture('Derived'))
        expected=catalog['Members'][0]
        resolver=ExternalPropertyHierarchy(catalog)
        for current in ('Vendor.Widget','Vendor.LocalLeaf','Vendor.RemoteLeaf'):
            self.assertEqual(resolver.property(current,'Name'),expected)
        self.assertIsNone(resolver.property('Vendor.RemoteLeaf','Other'))
        self.assertIsNone(resolver.property('Vendor.RemoteLeaf','Name',{'Vendor.Widget'}))
        default=self.catalog(fixture(),fixture('Derived'),enabled=False)
        self.assertNotIn('Hierarchy',default)
        self.assertEqual(default['Members'],catalog['Members'])
        self.assertIsNone(ExternalPropertyHierarchy(default).property('Vendor.RemoteLeaf','Name'))

    def test_declared_name_blocks_fallback_even_if_unsupported_or_private(self):
        for defect in ('private_method','field','orphan_accessor','override'):
            with self.subTest(defect=defect):
                catalog=self.catalog(fixture(),fixture('Derived',defect))
                self.assertIn('Name',catalog['Hierarchy']['Owners']['Vendor.RemoteLeaf']['DeclaredNames'])
                self.assertIsNone(ExternalPropertyHierarchy(catalog).property('Vendor.RemoteLeaf','Name'))
        catalog=self.catalog(fixture(),fixture('Derived','override'),
            requests={'Vendor.Widget':['Name'],'Vendor.RemoteLeaf':['Name']})
        row=ExternalPropertyHierarchy(catalog).property('Vendor.RemoteLeaf','Name')
        self.assertEqual(row['MetadataOwner'],'Vendor.RemoteLeaf')

    def test_inherited_complete_method_group_and_nearest_declared_blockers(self):
        from csharp_external_method_binding import bind_external_scalar_method
        from csharp_external_usage import ExternalUsageCollector
        base = fixture(method_group=True)
        requests = {'Vendor.Widget':['Visit']}
        value = self.catalog(base, fixture('Derived',method_group=True), requests=requests)
        collector = ExternalUsageCollector(value)
        group = collector.inherited_method_group('Vendor.RemoteLeaf','Visit')
        self.assertEqual(len(group),2)
        self.assertTrue(all(row['MetadataOwner']=='Vendor.Widget' for row in group))
        for args in ([], ['System.Boolean']):
            row = bind_external_scalar_method(collector,'Vendor.Widget','Visit',args,proven_rows=group)
            self.assertEqual(row['ParameterTypes'],args)
        self.assertIsNone(bind_external_scalar_method(collector,'Vendor.Widget','Visit',['System.Int32'],proven_rows=group))
        for defect in ('private_method','field','override','static_method','optional_method','wrong_version'):
            with self.subTest(defect=defect):
                value=self.catalog(base,fixture('Derived',defect,method_group=True),requests=requests)
                self.assertIsNone(ExternalUsageCollector(value).inherited_method_group('Vendor.RemoteLeaf','Visit'))
        value=self.catalog(base,fixture('Derived','override',method_group=True),
                           requests={'Vendor.Widget':['Visit'],'Vendor.RemoteLeaf':['Visit']})
        group=ExternalUsageCollector(value).inherited_method_group('Vendor.RemoteLeaf','Visit')
        self.assertEqual([row['MetadataOwner'] for row in group],['Vendor.RemoteLeaf'])

    def test_static_qualifier_exact_ancestor_absence(self):
        from csharp_external_inherited import qualifier_ancestry_absent
        from csharp_external_method_binding import complete_static_qualifier_ancestry
        from csharp_external_source_property import record_source_class_inventory
        from csharp_receiver_binding import ReceiverBindings
        from csharp_syntax import parse_source
        class Catalog:
            pass
        obj={'AssemblyIdentity':'Core','ModuleMvid':'obj','ReferenceSha256':'core',
             'DeclaredNames':[],'Base':None,'ForwardedVia':['Facade']}
        base={'AssemblyIdentity':'Lib','ModuleMvid':'base','ReferenceSha256':'lib',
              'DeclaredNames':[],'Base':{'MetadataOwner':'System.Object','AssemblyIdentity':'Facade','SameModule':False}}
        graph={'Format':'ExternalClassHierarchy/v1','Names':['Color'],'Owners':{'Vendor.Widget':base,'System.Object':obj},
               'BlockedOwners':[],'ForwardedOwners':[]}
        self.assertTrue(qualifier_ancestry_absent(graph,'Vendor.Widget','Color'))
        catalog=Catalog(); catalog.catalog={'QualifierHierarchy':graph}
        bindings=ReceiverBindings(['Child','Parent'],external_types={'Vendor.Widget':('class',(),frozenset())})
        bindings.add_type('Child','class',True,('Child','global::Parent'))
        bindings.add_type('Parent','class',True,('Parent','external::Vendor.Widget'))
        for owner,raw in [('Child',b'class Child:Parent{}'),('Parent',b'class Parent:Widget{}')]:
            codec,tree=parse_source(raw)
            record_source_class_inventory(bindings,owner,tree.root_node.named_children[0],raw,codec)
        self.assertTrue(complete_static_qualifier_ancestry(bindings,'Child','Color',catalog))
        for defect in ('member','nested','wrong_base','same_module','blocked','unresolved','missing_terminal'):
            bad=copy.deepcopy(graph)
            if defect in ('member','nested'): bad['Owners']['Vendor.Widget']['DeclaredNames']=['Color']
            elif defect=='wrong_base': bad['Owners']['Vendor.Widget']['Base']['AssemblyIdentity']='Other'
            elif defect=='same_module': bad['Owners']['Vendor.Widget']['Base']['SameModule']=True
            elif defect=='blocked': bad['BlockedOwners']=['System.Object']
            elif defect=='unresolved': bad['ForwardedOwners']=['System.Object']
            else: bad['Owners'].pop('System.Object')
            with self.subTest(defect=defect):
                self.assertFalse(qualifier_ancestry_absent(bad,'Vendor.Widget','Color'))
        bindings.external_source_class_names['Parent']=frozenset({'Color'})
        self.assertFalse(complete_static_qualifier_ancestry(bindings,'Child','Color',catalog))
        bindings.external_source_class_names['Parent']=None
        self.assertFalse(complete_static_qualifier_ancestry(bindings,'Child','Color',catalog))

    def test_explicit_forwarded_hierarchy_exact_base_and_guards(self):
        from test_csharp_external_forwarders import node
        from csharp_external_inherited import make_hierarchy,make_qualifier_hierarchy
        from csharp_external_usage import ExternalUsageCollector
        owner='Example.Thing'
        real=node(1,'Concrete',defined=True)
        facade=node(2,'Facade',forward=real[1]['assembly'])
        derived=node(3,'Derived')
        for reference,payload in (real,facade,derived):
            payload.update(hierarchy={},hierarchy_blocked=[],hierarchy_forwarded=[])
        real[1]['hierarchy'][owner]={'declared':['Value'],'base':None}
        facade[1]['hierarchy_forwarded']=[owner]
        derived[1]['hierarchy']['Example.Leaf']={'declared':[],
            'base':{'owner':owner,'assembly':facade[1]['assembly'],'same_module':False}}
        parsed=[real,facade,derived]
        cache={}
        direct=make_hierarchy(parsed,{'Value'})
        self.assertNotIn(owner,direct['Owners'])
        graph=make_hierarchy(parsed,{'Value'},resolve_forwarders=True,forwarding_cache=cache)
        self.assertEqual(graph['ForwardedOwners'],[])
        self.assertEqual(graph['Owners'][owner]['ForwardedVia'],[facade[0]['AssemblyIdentity']])
        self.assertEqual(make_qualifier_hierarchy(parsed,{'Value'},resolve_forwarders=True,forwarding_cache=cache),graph)
        prop={**real[0],'Kind':'Property','Attribution':'exact','MetadataOwner':owner,
              'MetadataName':'Value','MetadataToken':0x17000001,'DocumentationId':'P:Example.Thing.Value',
              'ParameterTypes':[],'IsStatic':False,'ReturnType':'System.String',
              'GetterMetadataToken':0x06000001,'SetterMetadataToken':None,'SetterIsPublic':None}
        catalog={'Format':'ExternalMemberCatalog/v1','Members':[prop],
                 'References':[r for r,_ in parsed],'Unresolved':[],'Hierarchy':graph}
        self.assertEqual(ExternalUsageCollector(catalog).inherited_property('Example.Leaf','Value'),prop)
        self.assertIsNone(ExternalPropertyHierarchy(catalog).property('Example.Leaf','Value'))
        for mutation in ('wrong_version','same_module','hidden'):
            bad=copy.deepcopy(catalog)
            leaf=bad['Hierarchy']['Owners']['Example.Leaf']
            if mutation=='wrong_version':
                leaf['Base']['AssemblyIdentity']='Other'
            elif mutation=='same_module':
                leaf['Base']['SameModule']=True
            else:
                leaf['DeclaredNames']=['Value']
            self.assertIsNone(ExternalUsageCollector(bad).inherited_property('Example.Leaf','Value'))
        bad=copy.deepcopy(catalog)
        bad['Hierarchy']['Owners'][owner]['ForwardingChains'][0][-1]=copy.deepcopy(facade[0])
        with self.assertRaises(ValueError):ExternalUsageCollector(bad)
        self.assertNotIn(owner,make_hierarchy(parsed,{'Value'},resolve_forwarders=True,alias_only=True)['Owners'])
        wrong=copy.deepcopy(parsed);wrong[1][1]['forwarded_targets'][owner]=None
        self.assertNotIn(owner,make_hierarchy(wrong,{'Value'},resolve_forwarders=True)['Owners'])

    def test_wrong_assembly_ref_or_forwarded_duplicate_owner_abstains(self):
        for defect in ('wrong_version','retargetable'):
            with self.subTest(defect=defect):
                self.assertIsNone(ExternalPropertyHierarchy(self.catalog(fixture(),fixture('Derived',defect)))
                                  .property('Vendor.RemoteLeaf','Name'))
        for other in (fixture('Facade','forwarded'),fixture('Other','duplicate_base')):
            self.assertIsNone(ExternalPropertyHierarchy(self.catalog(fixture(),fixture('Derived'),other))
                              .property('Vendor.RemoteLeaf','Name'))
        catalog=self.catalog(fixture(),fixture('Derived'))
        malformed=copy.deepcopy(catalog)
        malformed['Hierarchy']['Owners']['Vendor.RemoteLeaf']['ReferenceSha256']='wrong'
        self.assertIsNone(ExternalPropertyHierarchy(malformed).property('Vendor.RemoteLeaf','Name'))
        malformed=copy.deepcopy(catalog)
        malformed['Hierarchy']['Owners']['Vendor.RemoteLeaf']['Base']['SameModule']=True
        self.assertIsNone(ExternalPropertyHierarchy(malformed).property('Vendor.RemoteLeaf','Name'))


if __name__=='__main__':unittest.main()
