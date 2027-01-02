"""Opt-in direct CLI constructor attribution and exact source anchors."""
from copy import deepcopy
import os
import struct
import tempfile
from pathlib import Path
import unittest

from csharp_external_catalog import external_member_catalog
from csharp_external_constructor_binding import bind_external_scalar_constructor, bind_external_constructor
from csharp_receiver_binding import ReceiverBindings
from csharp_syntax import parse_source, source_position
from test_csharp_external_catalog import fixture


class CatalogView:
    def __init__(self, members):
        self.rows = members

    def members(self, owner, name):
        return [r for r in self.rows if r["MetadataOwner"] == owner and r["MetadataName"] == name]


def member(owner, token, args, nominal=()):
    return {"MetadataOwner": owner, "MetadataName": ".ctor", "Kind": "Method",
            "MetadataToken": token, "ParameterTypes": list(args), "NominalParameters": list(nominal),
            "IsStatic": False, "Attribution": "exact", "RequiredParameters": True,
            "ReturnType": "System.Void", "Constructor": True}


class ConstructorTests(unittest.TestCase):
    def setUp(self):
        self.catalog = CatalogView([
            member("Example.Size",0x06000001,["System.Int32","System.Int32"]),
            member("Example.Size",0x06000002,["Example.Point"],[0]),
            member("Example.Point",0x06000003,["System.Int32","System.Int32"]),
            member("Example.Point",0x06000004,["System.Int32"]),
        ])

    def test_scalar_constructor_and_opaque_competitor(self):
        self.assertEqual(bind_external_scalar_constructor(self.catalog,"Example.Size",["System.Int32","System.Int32"])["MetadataToken"],0x06000001)
        self.assertIsNone(bind_external_scalar_constructor(self.catalog,"Example.Size",["Example.Point"]))
        self.assertIsNone(bind_external_scalar_constructor(self.catalog,"Example.Size",["System.Int64","System.Int32"]))
        for key,value in (("Constructor",False),("RequiredParameters",False),("IsStatic",True),("Attribution","candidate")):
            bad=CatalogView(deepcopy(self.catalog.rows))
            bad.rows[1][key]=value
            self.assertIsNone(bind_external_scalar_constructor(bad,"Example.Size",["System.Int32","System.Int32"]))
        dup=CatalogView(deepcopy(self.catalog.rows)+[deepcopy(self.catalog.rows[0])])
        self.assertIsNone(bind_external_scalar_constructor(dup,"Example.Size",["System.Int32","System.Int32"]))

    def bind(self, body, params="int w, int h, Example.Point p", extra=""):
        raw=f"using Example; {extra} class C {{ void Build({params}) {{ {body} }} }}".encode()
        codec,tree=parse_source(raw)
        bindings=ReceiverBindings(["C"]+(["Size"] if extra else []),external_types={
            "Example.Size":("struct",(),frozenset()),"Example.Point":("struct",(),frozenset()),
            "System.Int32":("struct",(),frozenset())})
        aliases=bindings.aliases(tree,raw,codec)
        pending=[tree.root_node]; method=None; node=None
        while pending:
            item=pending.pop()
            if item.type=="method_declaration":method=item
            if item.type=="object_creation_expression":node=item
            pending.extend(item.named_children)
        result=bind_external_constructor(node,method,"C",raw,codec,bindings,aliases,self.catalog)
        if result:
            row,anchor=result
            self.assertEqual(raw[anchor.start_byte:anchor.end_byte],b"new")
            self.assertEqual(source_position(raw,anchor,codec,"Case.cs")["column"],raw.index(b"new")+1)
            return row
        return None

    def test_explicit_type_and_exact_positional_scalar(self):
        for expression, token in (
            ("var a = new Size(1,2);",0x06000001),
            ("var a = new Example.Size(w,h);",0x06000001),
            ("var a = new global::Example.Point(1);",0x06000004),
        ):
            with self.subTest(expression=expression):
                self.assertEqual(self.bind(expression)["MetadataToken"],token)

    def test_no_nominal_named_implicit_or_shadowed_type(self):
        for body in ("var a = new Size(p);","var a = new Size(w:1,h:2);",
                     "var a = new Size(1L,2);","Size a = new(1,2);",
                     "System.Func<Size> f = () => new Size(1,2);"):
            with self.subTest(body=body):self.assertIsNone(self.bind(body))
        self.assertIsNone(self.bind("var a = new Size(1,2);",extra="class Size {}"))

    def test_list_generic_zero_only(self):
        definition="System.Collections.Generic.List`1"
        row=member(definition,0x06000005,[])
        row.update(GenericOwnerArity=1,DeclaringTypeToken=0x02000001,OwnerParameterSlots=[],
                   ConstructorArityBlockers=[{"MetadataToken":0x06000006,"Arity":1},
                                             {"MetadataToken":0x06000007,"Arity":1}])
        self.catalog=CatalogView([row])
        cases=(
            ("new List<int>()",True),("new List<string> { \"hello\" }",True),
            ("new System.Collections.Generic.List<object>()",True),
            ("new global::System.Collections.Generic.List<object>()",True),
            ("new List<int>(1)",False),("new List<int>(new int[]{1})",False),
            ("new List<List<int>>()",False),("new List<T>()",False),
            ("new Shadow.List<int>()",False),("new()",False))
        for expression, expected in cases:
            raw=("using System.Collections.Generic; class C { void Build<T>() { List<int> a = "+expression+"; } } namespace Shadow { class List<T> {} }").encode()
            codec,tree=parse_source(raw)
            bindings=ReceiverBindings(["C","Shadow.List`1"],external_types={definition:("class",(),frozenset())})
            aliases=bindings.aliases(tree,raw,codec)
            pending=[tree.root_node]; method=None; node=None
            while pending:
                item=pending.pop()
                if item.type=="method_declaration":method=item
                if item.type in ("object_creation_expression","implicit_object_creation_expression"):node=item
                pending.extend(item.named_children)
            with self.subTest(expression=expression):
                result=bind_external_constructor(node,method,"C",raw,codec,bindings,aliases,self.catalog)
                self.assertEqual(bool(result),expected)
                if result:
                    self.assertEqual(result[0],row)
                    self.assertEqual(raw[result[1].start_byte:result[1].end_byte],b"new")

    def test_real_list_constructor_metadata_when_supplied(self):
        from csharp_external_usage import validate_catalog
        definition="System.Collections.Generic.List`1"
        for variable in ("XANY_LIST_CTOR_NET48_REFERENCE","XANY_LIST_CTOR_NET9_REFERENCE"):
            value=os.environ.get(variable)
            if not value:continue
            with self.subTest(variable=variable):
                data=external_member_catalog([{"FullPath":value}],Path("Fixture.csproj"),
                    {definition:[".ctor"]},generic_methods=True,constructor_arity=True)
                validate_catalog(data)
                self.assertEqual(len(data["Members"]),1)
                self.assertFalse(data["Unresolved"])
                row=data["Members"][0]
                self.assertEqual(row["DocumentationId"],"M:"+definition+".#ctor")
                self.assertEqual([b["Arity"] for b in row["ConstructorArityBlockers"]],[1,1])
                for key,value in (("GenericOwnerArity",True),("DeclaringTypeToken",1),("OwnerParameterSlots",[0]),
                                  ("ConstructorArityBlockers",[])):
                    bad=deepcopy(data);bad["Members"][0][key]=value
                    with self.assertRaises(ValueError):
                        validate_catalog(bad)
                cat=CatalogView(data["Members"])
                self.assertEqual(bind_external_scalar_constructor(cat,definition,[]),row)
                self.assertIsNone(bind_external_scalar_constructor(cat,definition,["System.Int32"]))

    def test_raw_constructor_metadata_fail_closed(self):
        # Reuse the tiny PE fixture but rewrite its ordinary methods to CLR
        # instance constructors. The getter is unrelated to the .ctor group.
        # Mutate exact MethodDef flags and signature bytes independently.
        data=fixture()
        old=b"Read\0get_Size\0"
        new=b".ctor\0et_Size\0"
        self.assertEqual(len(old),len(new));self.assertEqual(data.count(old),1)
        data=data.replace(old,new)
        method_index=len(b"\0Tiny.dll\0Thing\0Example\0")
        row0=struct.pack("<IHHHHH",0,0,6,method_index,5,1)
        row1=struct.pack("<IHHHHH",0,0,6,method_index,9,1)
        ctor0=struct.pack("<IHHHHH",0,0,0x1886,method_index,5,1)
        ctor1=struct.pack("<IHHHHH",0,0,0x1886,method_index,9,1)
        self.assertEqual(data.count(row0),1);self.assertEqual(data.count(row1),1)
        data=data.replace(row0,ctor0).replace(row1,ctor1)
        old_sig=b"\x03\x20\x00\x08\x04\x20\x01\x08\x08"
        new_sig=b"\x03\x20\x00\x01\x04\x20\x01\x01\x08"
        self.assertEqual(data.count(old_sig),1)
        data=data.replace(old_sig,new_sig)
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"Tiny.dll"
            def catalog(raw):
                p.write_bytes(raw)
                return external_member_catalog([{"FullPath":str(p)}],p.parent/"Fixture.csproj",{"Example.Thing":[".ctor"]})
            valid=catalog(data)
            self.assertEqual(len(valid["Members"]),2)
            self.assertEqual(valid["Members"][1]["DocumentationId"],"M:Example.Thing.#ctor(System.Int32)")
            for flags in (0x886,0x1881,0x1896,0x18c6):
                bad=struct.pack("<IHHHHH",0,0,flags,method_index,9,1)
                self.assertFalse(catalog(data.replace(ctor1,bad))["Members"])
            self.assertFalse(catalog(data.replace(new_sig,old_sig))["Members"])
            # Non-ordinary MethodImpl and optional parameters block the group.
            bad_impl=struct.pack("<IHHHHH",0,3,0x1886,method_index,9,1)
            self.assertFalse(catalog(data.replace(ctor1,bad_impl))["Members"])

    def test_real_drawing_reference_when_supplied(self):
        for variable in ("XANY_CTOR_NET48_REFERENCE","XANY_CTOR_NET9_REFERENCE"):
            value=os.environ.get(variable)
            if not value:continue
            with self.subTest(variable=variable):
                data=external_member_catalog([{"FullPath":value}],Path("Fixture.csproj"),
                    {"System.Drawing.Size":[".ctor"],"System.Drawing.Point":[".ctor"]})
                self.assertEqual(len(data["Members"]),5)
                self.assertFalse(data["Unresolved"])
                self.assertEqual(sum(bool(row["NominalParameters"]) for row in data["Members"]),2)
                catalog=CatalogView(data["Members"])
                for owner,args in (("System.Drawing.Size",["System.Int32"]*2),("System.Drawing.Point",["System.Int32"]*2),
                                   ("System.Drawing.Point",["System.Int32"])):
                    row=bind_external_scalar_constructor(catalog,owner,args)
                    self.assertEqual(row["DocumentationId"],"M:"+owner+".#ctor("+",".join(args)+")")
                self.assertIsNone(bind_external_scalar_constructor(catalog,"System.Drawing.Size",["System.Drawing.Point"]))


if __name__=="__main__":unittest.main()
