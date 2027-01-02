"""Explicit by-value extension receiver parameters are ordinary typed values."""
import unittest
import test_csharp_external_property_binding as helpers


class ExtensionThisReceiverTests(unittest.TestCase):
    def collect(self, parameter, body, class_mod='static', method_mod='static'):
        types,payload=helpers.ExternalPropertyTests().metadata()
        raw=f'namespace Sample {{ {class_mod} class C {{ {method_mod} int Run({parameter}) {{ {body} }} }} }}'.encode()
        return [(r['MetadataName'],op) for _,_,r,op in helpers.collect(raw,types,helpers.Catalog(payload))]

    def test_ordinary_extension_value(self):
        self.assertEqual(self.collect('this Example.Thing thing','return thing.Size;'),[('Size','Read')])
        self.assertEqual(self.collect('this Example.Thing thing,int[] xs','foreach(var x in xs) _=thing.Size;return 0;'),[('Size','Read')])

    def test_unsupported_modifier_and_nonextension_context(self):
        for params,kwargs in (
            ('this ref Example.Thing thing',{}),
            ('this in Example.Thing thing',{}),
            ('this scoped Example.Thing thing',{}),
            ('this Example.Thing thing',{'class_mod':''}),
            ('this Example.Thing thing',{'method_mod':''}),
            ('int n,this Example.Thing thing',{}),
        ):
            with self.subTest(params=params,kwargs=kwargs):
                self.assertFalse(self.collect(params,'return thing.Size;',**kwargs))
        self.assertFalse(self.collect('this Example.Thing thing','System.Func<int> callback=()=>thing.Size;return 0;'))


if __name__=='__main__': unittest.main()
