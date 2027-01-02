"""Exact complete String.Trim group, fail closed on all unsupported overloads."""
from copy import deepcopy
from pathlib import Path
import os
import unittest
from csharp_external_trim import complete_trim_group, bind_trim
from csharp_external_catalog import external_member_catalog
from csharp_external_usage import validate_catalog
from csharp_external_method_binding import bind_external_scalar_method


def row(args, token, size=2):
    return {'TrimGroup':True,'TrimGroupSize':size,'Kind':'Method','MetadataOwner':'System.String','MetadataName':'Trim',
            'Attribution':'exact','IsStatic':False,'ReturnType':'System.String','ParameterTypes':list(args),
            'RequiredParameters':args!=('System.Char[]',),'MetadataToken':0x06000000|token,
            'DocumentationId':'M:System.String.Trim'+('('+','.join(args)+')' if args else '')}


class TrimTests(unittest.TestCase):
    def setUp(self):
        self.fixed=row((),1)
        self.array=row(('System.Char[]',),2)
        self.char=row(('System.Char',),3,3)
        self.modern_fixed={**self.fixed,'TrimGroupSize':3}
        self.modern_array={**self.array,'TrimGroupSize':3}

    def test_fixed_identity_beats_possible_expansion(self):
        for group in ([self.fixed,self.array],[self.modern_fixed,self.modern_array,self.char]):
            self.assertTrue(complete_trim_group(group))
            self.assertIs(bind_trim(group,()),group[0])
            for args in (('System.Char[]',),('System.Int32',),('System.Char','System.Char'),('System.Object',)):
                self.assertIsNone(bind_trim(group,args))
            self.assertIsNone(bind_trim(group,(),static=True))
        self.assertIsNone(bind_trim([self.fixed,self.array],('System.Char',)))
        self.assertIs(bind_trim([self.modern_fixed,self.char,self.modern_array],('System.Char',)),self.char)

    def test_incomplete_or_opaque_group_abstains(self):
        for group in ([self.fixed],[self.fixed,self.char],[self.array], [self.fixed,self.array,self.array],
                      [self.fixed,self.array,row(('System.String',),4)],
                      [self.fixed,{**self.array,'RequiredParameters':True}],
                      [self.fixed,{**self.array,'TrimGroup':False}],
                      [self.fixed,{**self.array,'MetadataToken':self.fixed['MetadataToken']}],
                      [self.fixed,{**self.array,'IsStatic':True}],
                      [self.fixed,{**self.array,'AssemblyIdentity':'other'}]):
            self.assertFalse(complete_trim_group(group))
            self.assertIsNone(bind_trim(group,()))
        self.assertIsNone(bind_external_scalar_method(None,'System.String','Trim',(),proven_rows=[self.fixed]))
        self.assertIsNone(bind_external_scalar_method(None,'Other','Trim',(),proven_rows=[self.fixed,self.array]))

    def test_genuine_clr_definitions_when_available(self):
        for name,arity in [('XANY_TRIM_NET48_REFERENCE',2),('XANY_TRIM_NET9_REFERENCE',3)]:
            value=os.environ.get(name)
            if not value:
                continue
            catalog=external_member_catalog([{'FullPath':str(Path(value).resolve())}],Path('Fixture.csproj'),
                                            {'System.String':['Trim']})
            validate_catalog(catalog)
            self.assertFalse(catalog['Unresolved'])
            group=catalog['Members']
            self.assertEqual(len(group),arity)
            self.assertTrue(complete_trim_group(group))
            self.assertIsNotNone(bind_trim(group,()))
            self.assertEqual(bind_trim(group,('System.Char',)) is not None,arity==3)
            self.assertIsNone(bind_trim(group,('System.Char[]',)))
            for index in range(len(group)):
                malformed=deepcopy(catalog);del malformed['Members'][index]
                with self.assertRaises(ValueError): validate_catalog(malformed)


if __name__=='__main__': unittest.main()
