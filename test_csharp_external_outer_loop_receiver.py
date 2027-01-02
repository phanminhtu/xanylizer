"""External receiver declarations survive non-shadowing ordinary loop bodies."""
import unittest
import test_csharp_external_property_binding as helpers


class OuterLoopReceiverTests(unittest.TestCase):
    def metadata(self):
        types, payload = helpers.ExternalPropertyTests().metadata()
        return types, helpers.Catalog(payload)

    def collect(self, body, fields=None, args='Example.Thing thing, int[] source'):
        types, catalog = self.metadata()
        raw = f'namespace Sample {{ class C {{ Example.Thing field; void Run({args}) {{ {body} }} }} }}'.encode()
        fields = fields if fields is not None else {('Sample.C','field'):('@external::Example.Thing',False,True,False,False,False)}
        return helpers.collect(raw, types, catalog, fields=fields)

    def test_loop_boundaries_for_parameters_locals_and_this(self):
        for body in (
            'for(int i=0;i<1;i++) _=thing.Size;',
            'foreach(var item in source) _=thing.Size;',
            'foreach(var item in source) { Example.Thing value=thing; _=value.Size; }',
            'Example.Thing value=thing; foreach(var item in source) _=value.Size;',
            'for(int i=0;i<1;i++) { foreach(int item in source) _=this.field.Size; }',
            'foreach(var item in source) _=field.Size;',
        ):
            with self.subTest(body=body):
                self.assertEqual([op for _,_,_,op in self.collect(body)], ['Read'])

    def test_loop_variable_shadow_and_opaque_scope_abstain(self):
        for body in (
            'for(int field=0;field<1;field++) _=field.Size;',
            'foreach(var field in source) _=field.Size;',
            'for(int i=0;i<thing.Size;i++) {}',
            'for(int i=0;i<1;i++) { System.Action cb=()=>{_=thing.Size;}; }',
            'foreach(var (x,y) in source) _=thing.Size;',
            'for(int i=0;thing is Example.Thing value;i++) _=thing.Size;',
            r'for(int \u0066ield=0;\u0066ield<1;\u0066ield++) _=field.Size;',
        ):
            with self.subTest(body=body):
                self.assertFalse(self.collect(body))


if __name__=='__main__':
    unittest.main()
