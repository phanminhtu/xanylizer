"""Exact fixed constructor arity proof: omit inaccessible/opaque candidates."""
from copy import deepcopy
import struct
import tempfile
from pathlib import Path
import unittest
from csharp_external_catalog import external_member_catalog
from csharp_external_usage import validate_catalog
from csharp_external_constructor_binding import bind_external_scalar_constructor
from test_csharp_external_constructor_binding import CatalogView
from test_csharp_external_catalog import fixture


class ConstructorArityTests(unittest.TestCase):
    def raw(self, optional=False, flags=0x1884):
        data=fixture(optional=optional).replace(b"Read\0get_Size\0",b".ctor\0et_Size\0")
        index=len(b"\0Tiny.dll\0Thing\0Example\0")
        row0=struct.pack("<IHHHHH",0,0,6,index,5,1)
        row1=struct.pack("<IHHHHH",0,0,6,index,9,1)
        ctor0=struct.pack("<IHHHHH",0,0,0x1886,index,5,1)
        ctor1=struct.pack("<IHHHHH",0,0,flags,index,9,1)
        self.assertEqual(data.count(row0),1); self.assertEqual(data.count(row1),1)
        old_sig=b"\x03\x20\x00\x08\x04\x20\x01\x08\x08"
        new_sig=b"\x03\x20\x00\x01\x04\x20\x01\x01\x08"
        self.assertEqual(data.count(old_sig),1)
        return data.replace(row0,ctor0).replace(row1,ctor1).replace(old_sig,new_sig)

    def catalog(self, data, mode):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'Tiny.dll'; p.write_bytes(data)
            return external_member_catalog([{'FullPath':str(p)}],p.parent/'Fixture.csproj',
                {'Example.Thing':['.ctor']},constructor_arity=mode)

    def test_nominal_fixed_protected_competitor(self):
        raw=self.raw()
        self.assertFalse(self.catalog(raw,False)['Members'])
        d=self.catalog(raw,True)
        validate_catalog(d)
        self.assertEqual(len(d['Members']),1)
        row=d['Members'][0]
        self.assertEqual(row['ParameterTypes'],[])
        self.assertEqual(row['ConstructorArityBlockers'],[{'MetadataToken':0x06000002,'Arity':1}])
        cat=CatalogView(d['Members'])
        self.assertEqual(bind_external_scalar_constructor(cat,'Example.Thing',[])['MetadataToken'],0x06000001)
        self.assertIsNone(bind_external_scalar_constructor(cat,'Example.Thing',['System.Int32']))

    def test_unknown_varargs_and_optional_fail_closed(self):
        for raw in (self.raw(optional=True),self.raw(flags=0x1880),self.raw(flags=0x1894),
                    self.raw().replace(b'\x04\x20\x01\x01\x08',b'\x04\x25\x01\x01\x08'),
                    self.raw().replace(b'\x04\x20\x01\x01\x08',b'\x04\x20\x01\x01\x1d')):
            with self.subTest(raw=hash(raw)):
                self.assertFalse(self.catalog(raw,True)['Members'])

    def test_tampered_mode_and_arity(self):
        good=self.catalog(self.raw(),True)
        for bad in ([],[{'MetadataToken':0x06000002,'Arity':0}],
                    [{'MetadataToken':0x06000001,'Arity':1}],
                    [{'MetadataToken':0x17000002,'Arity':1}],
                    [{'MetadataToken':0x06000002,'Arity':-1}],
                    [{'MetadataToken':0x06000002,'Arity':1}]*2):
            d=deepcopy(good); d['Members'][0]['ConstructorArityBlockers']=bad
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                validate_catalog(d)
        d=deepcopy(good); d.pop('ConstructorArity')
        with self.assertRaises(ValueError):
            validate_catalog(d)


if __name__=='__main__':
    unittest.main()
