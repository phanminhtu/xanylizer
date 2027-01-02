"""Exact literal enum attribute arguments; suffix/nonattribute enum collision."""
import unittest
from csharp_external_attribute_binding import bind_external_attribute_constructor, member_attribute_owner
from csharp_external_source_property import record_source_class_inventory
from csharp_external_method_binding import record_qualifier_namespaces
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source
from test_csharp_external_attribute_binding import identity


class Catalog:
    attribute_type_names={'MarkAttribute'}
    def __init__(self):
        self.catalog={'AttributeConstructors':True,'ConstructorEnumTypes':['Example.Mark'],'QualifierHierarchy':{
            'Format':'ExternalClassHierarchy/v1','Names':['Mark','MarkAttribute','MarkAttributeAttribute','Example'],
            'BlockedOwners':['Example.Mark'],'ForwardedOwners':['Example.Mark'],
            'Owners':{'System.Object':identity('System.Object'),
                      'System.Attribute':identity('System.Attribute','System.Object'),
                      'Example.MarkAttribute':identity('Example.MarkAttribute','System.Attribute')}}}
        domain={'MetadataOwner':'Example.Mark','MetadataToken':0x02000003,'TypeKind':'enum','Attribution':'exact'}
        self.rows=[{'AssemblyIdentity':'Fixture','ModuleMvid':'fixture','DefiningReference':{'Sha256':'hash'},
                    'MetadataOwner':'Example.MarkAttribute','MetadataName':'.ctor','Kind':'Method',
                    'MetadataToken':0x06000001,'ParameterTypes':['Example.Mark'],'NominalParameters':[0],
                    'ConstructorEnumParameters':[{'Index':0,'TypeIdentity':domain,
                                                  'Members':[{'Name':'Hidden','MetadataToken':0x04000001}]}],
                    'ReturnType':'System.Void','Constructor':True,'Attribution':'exact',
                    'RequiredParameters':True,'IsStatic':False}]
        # Exact scalar competitor (as in MethodImplAttribute short overload).
        self.rows.append({**self.rows[0],'MetadataToken':0x06000002,'ParameterTypes':['System.Int16'],
                          'NominalParameters':[]})
        self.rows[1].pop('ConstructorEnumParameters')
    def members(self,owner,name):
        return tuple(r for r in self.rows if r['MetadataOwner']==owner and r['MetadataName']==name)


class EnumAttributeTests(unittest.TestCase):
    def collect(self,source,enum_info=('struct',('System.Enum',),frozenset()),catalog=None):
        raw=source.encode();codec,tree=parse_source(raw)
        types=[];declarations=[];stack=[(tree.root_node,None)]
        external_types={'System.Object':('class',(),frozenset()),'System.Attribute':('class',(),frozenset()),
                        'Example.MarkAttribute':('class',(),frozenset()),'Example.Mark':enum_info}
        while stack:
            node,owner=stack.pop()
            if node.type=='class_declaration':
                name=node.child_by_field_name('name')
                simple=raw[name.start_byte:name.end_byte].decode(codec)
                owner=owner+'+'+simple if owner else simple
                types.append((node.start_byte,node.end_byte,owner))
                declarations.append((owner,node))
            stack.extend((child,owner) for child in node.named_children)
        bindings=ReceiverBindings([key for _,_,key in types],external_types=external_types)
        bindings.classes.update(key for _,_,key in types)
        bindings.external_qualifier_namespaces=set()
        aliases=bindings.aliases(tree,raw,codec)
        for owner,node in declarations:
            record_source_class_inventory(bindings,owner,node,raw,codec)
        stack=[tree.root_node];result=[]
        while stack:
            node=stack.pop()
            if node.type in ('namespace_declaration','file_scoped_namespace_declaration'):
                record_qualifier_namespaces(bindings,node,raw,codec)
            stack.extend(node.named_children)
        catalog=catalog or Catalog()
        stack=[tree.root_node]
        while stack:
            node=stack.pop()
            stack.extend(node.named_children)
            if node.type!='attribute':
                continue
            context=member_attribute_owner(node,types)
            if context:
                method,owner=context
                bound=bind_external_attribute_constructor(node,method,owner,raw,codec,bindings,aliases,catalog)
                if bound:
                    row,anchor=bound
                    self.assertEqual(anchor,node.child_by_field_name('name'))
                    result.append(row['MetadataToken'])
        return result

    def test_exact_ordinary_and_suffix_collision(self):
        for attr in ('Mark(Mark.Hidden)','MarkAttribute(Mark.Hidden)',
                     'Example.Mark(Example.Mark.Hidden)',
                     'global::Example.Mark(global::Example.Mark.Hidden)',
                     'MarkAttribute(global::Example.Mark.Hidden)'):
            with self.subTest(attr=attr):
                self.assertEqual(self.collect(f'using Example; class Outer {{ class C {{ [{attr}] int X; }} }}'),
                                 [0x06000001])

    def test_fail_closed(self):
        for args in ('Mark.Unknown','Mark.Hidden|Mark.Hidden','(Mark)0','value:Mark.Hidden',
                     'Field=Mark.Hidden','0','(short)0'):
            with self.subTest(args=args):
                self.assertFalse(self.collect(f'using Example; class C {{ [Mark({args})] int X; }}'))
        self.assertFalse(self.collect('using Example; class C { const int Mark=0; [Mark(Mark.Hidden)] int X; }'))
        self.assertFalse(self.collect('using Example; using Alias=Example.Mark; class C { [Mark(Alias.Hidden)] int X; }'))
        self.assertFalse(self.collect('using Example; class C { class Mark{} [Mark(Mark.Hidden)] int X; }'))
        self.assertFalse(self.collect('using Example; class C { [Mark(Mark.Hidden)] void M(int Mark){} }'))
        self.assertFalse(self.collect('using Example; class C { [Mark(Mark.Hidden)] int X; }',
                                      enum_info=('class',('System.Object',),frozenset())))
        catalog=Catalog();catalog.rows[0].pop('ConstructorEnumParameters')
        self.assertFalse(self.collect('using Example; class C { [Mark(Mark.Hidden)] int X; }',catalog=catalog))


if __name__=='__main__':unittest.main()
