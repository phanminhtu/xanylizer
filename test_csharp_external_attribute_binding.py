"""Exact attribute names and suffix lookup; a single Read only."""
import unittest
from copy import deepcopy
from csharp_external_attribute_binding import bind_external_attribute_constructor, member_attribute_owner
from csharp_external_source_property import record_source_class_inventory
from csharp_external_method_binding import record_qualifier_namespaces
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source, source_position


def identity(name,base=None):
    return {'AssemblyIdentity':'Fixture','ModuleMvid':'fixture','ReferenceSha256':'hash',
            'DeclaredNames':[],'Base':{'MetadataOwner':base,'AssemblyIdentity':'Fixture','SameModule':True} if base else None}


class Catalog:
    attribute_type_names={'MarkAttribute'}
    def __init__(self):
        self.catalog={'AttributeConstructors':True,'QualifierHierarchy':{
            'Format':'ExternalClassHierarchy/v1','Names':['Mark','MarkAttribute','MarkAttributeAttribute','Example'],
            'BlockedOwners':[],'ForwardedOwners':[],
            'Owners':{'System.Object':identity('System.Object'),
                      'System.Attribute':identity('System.Attribute','System.Object'),
                      'Example.MarkAttribute':identity('Example.MarkAttribute','System.Attribute')}}}
        self.rows=[]
        for i,args in enumerate(([],['System.String'],['System.Int32'],['System.Boolean'])):
            self.rows.append({'AssemblyIdentity':'Fixture','ModuleMvid':'fixture','DefiningReference':{'Sha256':'hash'},
                              'MetadataOwner':'Example.MarkAttribute','MetadataName':'.ctor','Kind':'Method',
                              'MetadataToken':0x06000001+i,'ParameterTypes':args,'NominalParameters':[],
                              'ReturnType':'System.Void','Constructor':True,'Attribution':'exact',
                              'RequiredParameters':True,'IsStatic':False})
    def members(self,owner,name):
        return tuple(r for r in self.rows if r['MetadataOwner']==owner and r['MetadataName']==name)


class AttributeBindingTests(unittest.TestCase):
    def collect(self, source, extra_types=(), external=(), catalog=None):
        raw=source.encode(); codec,tree=parse_source(raw)
        types=[]; declarations=[]; stack=[(tree.root_node,None)]
        external_types={owner:('class',(),frozenset()) for owner in
                        ('System.Object','System.Attribute','Example.MarkAttribute',*external)}
        while stack:
            node,owner=stack.pop()
            if node.type=='class_declaration':
                name=node.child_by_field_name('name')
                simple=raw[name.start_byte:name.end_byte].decode(codec)
                owner=owner+'+'+simple if owner else simple
                types.append((node.start_byte,node.end_byte,owner))
                declarations.append((owner,node))
            stack.extend((child,owner) for child in node.named_children)
        bindings=ReceiverBindings([key for _,_,key in types]+list(extra_types),external_types=external_types)
        bindings.classes.update(key for _,_,key in types)
        bindings.external_qualifier_namespaces=set()
        aliases=bindings.aliases(tree,raw,codec)
        catalog=catalog or Catalog()
        stack=[tree.root_node]; result=[]
        for owner,node in declarations:
            record_source_class_inventory(bindings,owner,node,raw,codec)
        while stack:
            node=stack.pop()
            if node.type in ('namespace_declaration','file_scoped_namespace_declaration'):
                record_qualifier_namespaces(bindings,node,raw,codec)
            stack.extend(node.named_children)
        stack=[tree.root_node]
        while stack:
            node=stack.pop()
            stack.extend(node.named_children)
            if node.type!='attribute':
                continue
            context=member_attribute_owner(node,types)
            if not context:
                continue
            method,owner=context
            bound=bind_external_attribute_constructor(node,method,owner,raw,codec,bindings,aliases,catalog)
            if bound:
                row,name=bound
                self.assertEqual(row['MetadataOwner'],'Example.MarkAttribute')
                result.append((source_position(raw,name,codec,'Case.cs')['column'],row['ParameterTypes']))
        return sorted(result)

    def test_exact_name_suffix_qualified_anchor(self):
        source='using Example; class Outer { class Inner { [Mark("x"),MarkAttribute(1),Example.Mark(false),global::Example.MarkAttribute] int X; }}'
        result=self.collect(source)
        self.assertEqual([types for _,types in result],[['System.String'],['System.Int32'],['System.Boolean'],[]])
        for (column,_),text in zip(result,('Mark("x")','MarkAttribute(1)','Example.Mark(false)','global::Example.MarkAttribute]')):
            self.assertEqual(column,source.index(text)+1)

    def test_name_and_suffix_blockers(self):
        body='[Mark("x")] int X;'
        for prefix,types,external in (
            ('using Example; using Mark=Example.MarkAttribute;',(),()),
            ('using Example;','Other.MarkAttribute'.split(),()),
            ('using Example;',(),('Example.Mark',)),
            ('using Example; using Other;',(),('Other.MarkAttribute',)),
            ('using static Example.MarkAttribute; using Example;',(),()),
        ):
            with self.subTest(prefix=prefix,types=types,external=external):
                self.assertFalse(self.collect(prefix+' class C { '+body+' }',types,external))
        self.assertFalse(self.collect('using Example; class C { class MarkAttribute {} '+body+' }'))
        self.assertFalse(self.collect('using Example; class C { [Mark] void M<Mark>() {} }'))
        self.assertTrue(self.collect('using Mark=Other; class C { [global::Example.MarkAttribute] int X; }'))

    def test_unsupported_argument_scope_and_bases(self):
        for attr in ('Mark(null)','Mark(Name="x")','Mark(name:"x")','Mark("x"+"y")','Mark(-1)','@Mark','Mark(1L)'):
            with self.subTest(attr=attr):
                self.assertFalse(self.collect(f'using Example; class C {{ [{attr}] int X; }}'))
        self.assertFalse(self.collect('using Example; [Mark] class C {}'))
        self.assertFalse(self.collect('using Example; class C { [field:Mark] int X; }'))
        catalog=Catalog(); catalog.catalog['QualifierHierarchy']['Owners']['Example.MarkAttribute']['Base']=None
        self.assertFalse(self.collect('using Example; class C { [Mark] int X; }',catalog=catalog))
        catalog=Catalog(); catalog.catalog['QualifierHierarchy']['Owners']['System.Object']['DeclaredNames']=['Mark']
        self.assertFalse(self.collect('using Example; class C { [Mark] int X; }',catalog=catalog))


if __name__=='__main__':unittest.main()
