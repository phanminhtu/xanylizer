"""Outer exact receiver identity in an ordinary foreach collection expression."""
import unittest
import test_csharp_external_property_binding as helpers


class ForeachHeaderReceiverTests(unittest.TestCase):
    def collect(self, body, parameters='Example.Thing input'):
        types,catalog=helpers.ExternalPropertyTests().metadata()
        raw=f'namespace Sample {{ static class C {{ static void Run({parameters}) {{ {body} }} }} }}'.encode()
        return [(row['MetadataName'],op) for _,_,row,op in helpers.collect(raw,types,helpers.Catalog(catalog))]

    def test_outer_parameter_and_local(self):
        for params,body in (
            ('Example.Thing input','foreach(var n in input.Size) {}'),
            ('this Example.Thing input','foreach(var n in input.Size) {}'),
            ('Example.Thing input','Example.Thing local=input; foreach(var n in local.Size) {}'),
            ('Example.Thing input','var local=input; foreach(var n in local.Size) {}'),
            ('Example.Thing input','foreach(var n in input.Size) { _=input.Size; }'),
        ):
            with self.subTest(body=body,params=params):
                self.assertEqual(self.collect(body,params),[('Size','Read')]*body.count('.Size'))

    def test_opaque_or_shadowing_header_abstains(self):
        for body in (
            'foreach(var input in input.Size) {}',
            'foreach(var (a,b) in input.Size) {}',
            'await foreach(var n in input.Size) {}',
            'foreach(ref var n in input.Size) {}',
            'foreach(var n in input.Size is int a ? source : other) {}',
            r'foreach(var \u0069nput in input.Size) {}',
            'System.Action callback=()=>{ foreach(var n in input.Size) {} };',
        ):
            with self.subTest(body=body):
                self.assertFalse(self.collect(body))


if __name__=='__main__': unittest.main()
