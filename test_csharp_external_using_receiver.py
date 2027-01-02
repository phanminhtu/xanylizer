"""Explicit using resource identity in body and ordinary nested loop scope."""
import unittest
import test_csharp_external_property_binding as helpers


class UsingReceiverTests(unittest.TestCase):
    def collect(self, body, parameters='Example.Thing input, int[] source'):
        types,catalog=helpers.ExternalPropertyTests().metadata()
        raw=f'namespace Sample {{ class C {{ void Run({parameters}) {{ {body} }} }} }}'.encode()
        return [(row['MetadataName'],op) for _,_,row,op in helpers.collect(raw,types,helpers.Catalog(catalog))]

    def test_explicit_scope(self):
        for body in (
            'using (Example.Thing value=input) { _=value.Size; }',
            'using (global::Example.Thing value=input) { _=value.Size; }',
            'using (Example.Thing value=input) { foreach(var x in source) _=value.Size; }',
            'using (Example.Thing value=input) { foreach(var x in value.Size) {} }',
            'using (Example.Thing value=input) { for(int i=0;i<1;i++) _=value.Size; }',
            'using (Example.Thing value=input) { using(Example.Thing other=input) { _=value.Size; _=other.Size; } }',
            'using (Example.Thing value=input) { _=value.Size; } using(Example.Thing value=input) { _=value.Size; }',
        ):
            with self.subTest(body=body):
                count=2 if body.count('.Size')==2 else 1
                self.assertEqual(self.collect(body),[('Size','Read')]*count)

    def test_abstentions(self):
        for body in (
            'using (var value=input) { _=value.Size; }',
            'using (Example.Thing value=input, other=input) { _=value.Size; }',
            'using (Example.Thing value=input) _=value.Size;',
            'using (Example.Thing value=input) { System.Action a=()=>{_=value.Size;}; }',
            'using (Example.Thing value=input) { foreach(var value in source) _=value.Size; }',
            'using (Example.Thing value=input) { { int value=0; _=value.Size; } }',
            'using (Example.Thing value=input.Size) { _=unknown.Size; }',
            'using (Example.Thing value=input) {} _=value.Size;',
            'await using (Example.Thing value=input) { _=value.Size; }',
        ):
            with self.subTest(body=body):
                self.assertFalse(self.collect(body))


if __name__=='__main__': unittest.main()
