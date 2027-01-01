import json
import sqlite3
import struct
import unittest
from pathlib import Path
import runpy
import tempfile

from csharp_assembly_cache import AssemblyMetadataCache
from csharp_assembly_types import assembly_types, ExtensionInventory
from csharp_receiver_binding import ReceiverBindings
from csharp_scalar_binding import InterpolatedStringValue


def attributed_struct_fixture(mode):
    """Small CLI declarations with exact TypeDef custom attribute owners."""
    strings = bytearray(b'\0')
    def string(value):
        pos = len(strings)
        strings.extend(value.encode() + b'\0')
        return pos

    has_attr = mode in ('handler','unrelated','unknown','malformed')
    has_implicit = mode == 'implicit'
    generic = mode == 'generic'
    counts = {1: 1, 2: 4, 6: int(has_implicit), 10: 1, 12: int(has_attr)}
    if generic:
        counts[42] = 1
    valid = sum(1 << table for table in counts)
    tables = bytearray(struct.pack('<IBBBBQQ', 0,2,0,0,1,valid,0))
    tables.extend(struct.pack('<'+'I'*len(counts),*(counts[t] for t in sorted(counts))))
    attribute = ('ObsoleteAttribute' if mode == 'unrelated' else 'InterpolatedStringHandlerAttribute')
    ns = 'System' if mode == 'unrelated' else 'System.Runtime.CompilerServices'
    tables.extend(struct.pack('<HHH',0,string(attribute),string(ns)))
    for flags,name,space,parent in ((0,'<Module>','',0),(1,'Object','System',0),
                                  (1,'ValueType','System',8),(0x101,'Stamp','Example',12)):
        tables.extend(struct.pack('<IHHHHH',flags,string(name),string(space),parent,1,1))
    if has_implicit:
        tables.extend(struct.pack('<IHHHHH',0,0,0x816,string('op_Implicit'),0,1))
    tables.extend(struct.pack('<HHH',9,string('.ctor'),0))
    if has_attr:
        parent = ((5 if mode=='malformed' else 4)<<5)|3
        tables.extend(struct.pack('<HHH',parent,0 if mode=='unknown' else 11,0))
    if generic:
        tables.extend(struct.pack('<HHHH',0,0,8,string('T')))
    blob = b'\0'
    version = b'v4.0.30319\0\0'
    header=bytearray(b'BSJB'+struct.pack('<HHII',1,1,0,len(version))+version)
    header.extend(struct.pack('<HH',0,3))
    start=len(header)+12+20+16
    header.extend(struct.pack('<II',start,len(tables))+b'#~\0\0')
    header.extend(struct.pack('<II',start+len(tables),len(strings))+b'#Strings\0\0\0\0')
    header.extend(struct.pack('<II',start+len(tables)+len(strings),len(blob))+b'#Blob\0\0\0')
    metadata=header+tables+strings+blob
    data=bytearray(0x400+len(metadata))
    data[:2]=b'MZ'
    struct.pack_into('<I',data,0x3c,0x80)
    data[0x80:0x84]=b'PE\0\0'
    struct.pack_into('<HH',data,0x84,0x14c,1)
    struct.pack_into('<H',data,0x94,224)
    struct.pack_into('<H',data,0x98,0x10b)
    struct.pack_into('<I',data,0x98+92,16)
    struct.pack_into('<II',data,0x98+96+14*8,0x2000,72)
    struct.pack_into('<IIII',data,0x98+224+8,len(data)-0x200,0x2000,len(data)-0x200,0x200)
    struct.pack_into('<II',data,0x208,0x2200,len(metadata))
    data[0x400:]=metadata
    return data


class InterpolatedNonHandlerTests(unittest.TestCase):
    def test_complete_metadata_and_cache_fail_closed(self):
        for mode in ('clean','unrelated','handler','unknown','malformed','implicit','generic'):
            inventory = ExtensionInventory()
            found = assembly_types(attributed_struct_fixture(mode),{'op_Implicit'},inventory)
            row = found['Example.Stamp']
            self.assertEqual(len(row)>44 and row[44]=={'NonHandlerStruct':True},
                             mode in ('clean','unrelated'),mode)
            if mode=='clean':
                cache=AssemblyMetadataCache(sqlite3.connect(':memory:'))
                cache.put('sample',{'op_Implicit'},found,inventory)
                self.assertEqual(cache.get('sample',{'op_Implicit'})[0],found)
                invalid=dict(found)
                invalid['Example.Stamp']=row[:44]+({'NonHandlerStruct':1},)
                cache.put('invalid',{'op_Implicit'},invalid,inventory)
                self.assertIsNone(cache.get('invalid',{'op_Implicit'}))
        self.assertLess(len(assembly_types(attributed_struct_fixture('clean'),{'op_Implicit'})['Example.Stamp']),45)

    def test_only_complete_nonhandler_value_type_can_be_ruled_out(self):
        root=Path(__file__).resolve().parent
        fixture=root/'tests/binding/cli_interpolated_nonhandler_struct.json'
        raw=json.loads(fixture.read_text())
        metadata={name:(kind,tuple(bases),frozenset(members),indexer,*rest)
                  for name,(kind,bases,members,indexer,*rest) in raw.items()}
        bindings=ReceiverBindings([],external_types=metadata)
        value=InterpolatedStringValue('string')
        target='@external::System.DateTime'
        self.assertTrue(bindings.impossible_scalar_external_nominal_conversion(value,target))
        row=metadata['System.DateTime']
        for invalid in (row[:44],row[:44]+({},),row[:14]+(True,)+row[15:],
                        ('class',)+row[1:]):
            changed=dict(metadata,**{'System.DateTime':invalid})
            self.assertFalse(ReceiverBindings([],external_types=changed)
                             .impossible_scalar_external_nominal_conversion(value,target))
        self.assertFalse(bindings.impossible_scalar_external_nominal_conversion(value,'@external::System.FormattableString'))
        self.assertFalse(ReceiverBindings(['System.DateTime'],external_types=metadata)
                         .impossible_scalar_external_nominal_conversion(value,target))
        # Without the handler attribute witness the exact same source call
        # must abstain rather than cross the nearer overload group.
        run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        source=fixture.with_name('cli_interpolated_nonhandler_struct.cs.fixture').read_text()
        raw['System.DateTime']=raw['System.DateTime'][:44]
        raw['System.Guid']=raw['System.Guid'][:44]
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'guard.cs.fixture'
            path.write_text(source.replace('// call:parent','// skip'))
            path.with_name('guard.json').write_text(json.dumps(raw))
            self.assertEqual(run_case(path),2)


if __name__=='__main__':
    unittest.main()
