"""Opt-in exact Enumerable.Where identity and bounded predicate binding."""
from pathlib import Path
import os
import unittest

from csharp_external_catalog import external_member_catalog
from csharp_external_linq_binding import OWNER,SEQ,PREDICATES,exact_where_row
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

    def test_closed_receiver_can_preserve_exact_reference_without_changing_default(self):
        name='System.Collections.Generic.IEnumerable'+chr(96)+'1'
        reference='@external::'+name+'<#int>'
        bindings=ReceiverBindings(['C'],external_types={name:('interface',(),frozenset())})
        self.assertEqual(closed_generic_owner(reference,bindings),(name,1))
        self.assertEqual(closed_generic_owner(reference,bindings,include_reference=True),(name,1,reference))
        self.assertIsNone(closed_generic_owner('@external::'+name+'<!T>',bindings,include_reference=True))

if __name__=='__main__':unittest.main()
