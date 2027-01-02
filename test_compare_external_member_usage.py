"""Independent exact external edge joins; no source/compiler required."""
import copy
import runpy
from pathlib import Path
import unittest

raw_compare = runpy.run_path(str(Path(__file__).parent / "tools/compare-external-member-usage.py"))["compare"]



def compare(oracle, usage):
    manifest = {key: oracle[key] for key in ("Project","SourceCommit","SourceFingerprint","CompilationFingerprint")}
    manifest.update(Format=2, Engine="Roslyn", AnalysisLevel="Semantic", IsDirty=False,
                    CSharpOptions={"UnmappedTrees":0,"PreprocessorSymbols":["DEBUG"],"Sources":[{"Path":"Case.cs"}]})
    return raw_compare(oracle, usage, manifest, manifest_sha256="d"*64)


def fixture():
    module = "12345678-1234-1234-1234-123456789abc"
    assembly = "Example, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null"
    ref = {"FileName": "Example.dll", "Sha256": "1"*64, "Aliases": ["global"], "EmbedInteropTypes": False}
    oracle_ref = dict(ref, ModuleMvid=module, Kind="Assembly")
    reference = {"AssemblyIdentity": assembly, "ModuleMvid": module, "DefiningReference": ref}
    def member(name, token, kind="Method"):
        return dict(reference, MetadataOwner="Example.Type", MetadataName=name, Kind=kind,
                    MetadataToken=token, DocumentationId=("M:" if kind == "Method" else "P:")+"Example.Type."+name,
                    IsStatic=False, Attribution="exact", SetterIsPublic=True)
    a, b, prop = member("A", 0x06000001), member("A", 0x06000002), member("Value", 0x17000001, "Property")
    def oracle_member(row):
        return dict(row, DefiningReference=oracle_ref, Attribution="exact_definition_reference")
    def pos(line, target, operation="Invocation"):
        return {"File":"Case.cs", "Line":line, "Column":3, "Operation":operation, "TargetId":target}
    common = {"Project":"Case.csproj", "SourceCommit":"a"*40, "SourceFingerprint":"b"*64, "CompilationFingerprint":"c"*64}
    oracle = dict(common, Schema=1, RoslynManifestSha256="d"*64, CompilerInputKey="e"*64,
                  ReferenceInputs=[{"AssemblyIdentity":assembly, "Status":"observed_reference_file", "File":oracle_ref}],
                  Targets=[oracle_member(b), oracle_member(a), oracle_member(prop), oracle_member(prop),
                           dict(oracle_member(a), Attribution="definition_reference_missing", DefiningReference=None),
                           oracle_member(member("Other",0x06000003))],
                  Positions=[pos(1,1),pos(2,0),pos(3,2,"Read"),pos(3,3,"Read"),
                             pos(4,4),pos(5,5),pos(6,0,"Unknown"),pos(8,2,"Write")])
    catalog = {"Format":"ExternalMemberCatalog/v1", "References":[reference], "Members":[a,b,prop],
               "Unresolved":[{"MetadataOwner":"Example.Type","MetadataName":"Other","Reason":"unsupported_group"}]}
    usage = dict(common, Format="ExternalMemberUsage/v1", Coverage="bounded_explicit_proof",
                 Catalog=catalog,Targets=list(catalog["Members"]),DefineConstants=["DEBUG"],SourceFiles=["Case.cs"],
                 EvidenceSha256="f"*64, ReferenceInputs=[ref], Positions=[pos(1,0),pos(3,2,"Read")])
    return copy.deepcopy(oracle), copy.deepcopy(usage), pos


class ExternalComparisonTest(unittest.TestCase):
    def test_exact_join_and_independent_supported_denominator(self):
        oracle, usage, pos = fixture()
        result = compare(oracle, usage)
        self.assertEqual((result["supported_exact_expected"],result["matched"],result["missing_supported"]), (4,2,2))
        self.assertEqual(result["verified_precision"], 1.0)
        self.assertEqual(result["supported_recall"], .5)
        self.assertEqual(result["oracle_raw_position_targets"], 8)
        self.assertEqual(result["oracle_position_targets_by_class"], {
            "catalog_group_unresolved":1, "oracle_attribution_unverified":1,
            "supported_exact_target":4, "unsupported_operation":1})
        self.assertEqual([r["line"] for r in result["examples"]["missing_supported"]],[2,8])
        self.assertEqual(result["wrong"],0)

    def test_wrong_overload_unknown_position_and_operation_not_waived(self):
        oracle, usage, pos = fixture()
        usage["Positions"] += [pos(2,0),pos(4,0),pos(7,1),pos(8,2,"Read")]
        result = compare(oracle,usage)
        self.assertEqual((result["matched"],result["wrong"],result["unverified"]),(2,2,2))
        self.assertEqual(result["verified_precision"],2/6)
        self.assertEqual(result["examples"]["wrong"][0]["identity"]["metadata_token"],0x06000001)

    def test_incomplete_or_malformed_evidence_is_not_a_precision_claim(self):
        for field in ("SourceCommit","SourceFingerprint","CompilationFingerprint","Project"):
            with self.subTest(field=field):
                oracle,usage,_=fixture()
                usage[field]="x"
                with self.assertRaises(ValueError): compare(oracle,usage)
        oracle,usage,pos=fixture()
        usage["Catalog"]["References"][0]["DefiningReference"]["Sha256"]="f"*64
        with self.assertRaises(ValueError): compare(oracle,usage)
        oracle,usage,pos=fixture()
        usage["ReferenceInputs"][0]["Aliases"]=["other"]
        with self.assertRaises(ValueError): compare(oracle,usage)
        oracle,usage,pos=fixture()
        usage["SourceFiles"]=[]
        with self.assertRaises(ValueError): compare(oracle,usage)
        oracle,usage,pos=fixture()
        usage["DefineConstants"]=[]
        with self.assertRaises(ValueError): compare(oracle,usage)
        oracle,usage,pos=fixture()
        oracle["RoslynManifestSha256"]="0"*64
        with self.assertRaises(ValueError): compare(oracle,usage)
        oracle,usage,pos=fixture()
        usage["Targets"].pop()  # cannot silently shrink recall denominator
        with self.assertRaises(ValueError): compare(oracle,usage)
        oracle,usage,pos=fixture()
        usage["Positions"].append(pos(1,0))  # duplicate emitted edge
        with self.assertRaises(ValueError): compare(oracle,usage)
        oracle,usage,pos=fixture()
        usage["Positions"].append(pos(1,0,"Read"))  # method access is unsupported
        with self.assertRaises(ValueError): compare(oracle,usage)
        oracle,usage,pos=fixture()
        usage["Positions"][0]["File"]="../Case.cs"
        with self.assertRaises(ValueError): compare(oracle,usage)

    def test_same_group_unrepresented_oracle_overload_is_catalog_conflict(self):
        oracle,usage,_=fixture()
        # Removing a declaration in an otherwise claimed supported group must
        # not silently make the remaining recall denominator look complete.
        usage["Catalog"]["Members"].pop(1)
        usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"]=[]
        result=compare(oracle,usage)
        self.assertEqual(result["catalog_identity_conflicts"],1)

    def test_exact_constructor_read_is_not_ordinary_method_read(self):
        oracle,usage,pos=fixture()
        ref=usage["Catalog"]["Members"][0]
        ctor=dict(ref, MetadataName=".ctor", MetadataToken=0x06000009,
                  DocumentationId="M:Example.Type.#ctor(System.Int32)", Constructor=True,
                  RequiredParameters=True, ReturnType="System.Void",
                  ParameterTypes=["System.Int32"], NominalParameters=[])
        oracle_ctor=dict(ctor, DefiningReference=oracle["Targets"][0]["DefiningReference"],
                         Attribution="exact_definition_reference", GenericArity=0, IsExtension=False)
        oracle["Targets"].append(oracle_ctor)
        oracle["Positions"] += [pos(9,len(oracle["Targets"])-1,"Read"),
                                pos(10,len(oracle["Targets"])-1,"Unknown"),pos(11,0,"Read")]
        usage["Catalog"]["Members"].append(ctor)
        usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"].append(pos(9,len(usage["Targets"])-1,"Read"))
        result=compare(oracle,usage)
        self.assertEqual(result["matched"],3)
        self.assertEqual(result["supported_exact_expected"],5)
        self.assertEqual(result["oracle_position_targets_by_class"]["unsupported_operation"],3)
        bad=copy.deepcopy(usage)
        bad["Positions"].append(pos(11,1,"Read"))
        with self.assertRaises(ValueError):compare(oracle,bad)
        bad=copy.deepcopy(usage)
        bad["Catalog"]["Members"][-1]["Constructor"]=False
        bad["Targets"]=list(bad["Catalog"]["Members"])
        with self.assertRaises(ValueError):compare(oracle,bad)
        bad=copy.deepcopy(usage)
        bad["Catalog"]["Members"][-1]["NominalParameters"]=[0]
        bad["Targets"]=list(bad["Catalog"]["Members"])
        with self.assertRaises(ValueError):compare(oracle,bad)

    def test_indexer_parameterized_property_proof_and_nominal_abstention(self):
        oracle,usage,pos=fixture()
        base=usage["Catalog"]["Members"][2]
        indexer=dict(base, MetadataName="Item", MetadataToken=0x17000009,
                     DocumentationId="P:Example.Type.Item(System.Int32)", ParameterTypes=["System.Int32"],
                     Indexer=True,RequiredParameters=True,NominalParameters=[],GetterMetadataToken=0x06000010,
                     SetterMetadataToken=0x06000011)
        nominal=dict(indexer,MetadataToken=0x1700000a,DocumentationId="P:Example.Type.Item(Example.Key)",
                     ParameterTypes=["Example.Key"],NominalParameters=[0],GetterMetadataToken=0x06000012,
                     SetterMetadataToken=0x06000013)
        oracle_ref=oracle["Targets"][0]["DefiningReference"]
        oracle["Targets"] += [dict(row,DefiningReference=oracle_ref,Attribution="exact_definition_reference")
                              for row in (indexer,nominal)]
        oracle["Positions"] += [pos(9,len(oracle["Targets"])-2,"ReadWrite"),pos(10,len(oracle["Targets"])-1,"Read")]
        usage["Catalog"]["Indexers"]=True
        usage["Catalog"]["Members"] += [indexer,nominal]
        usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"].append(pos(9,len(usage["Targets"])-2,"ReadWrite"))
        result=compare(oracle,usage)
        self.assertEqual((result["matched"],result["missing_supported"]),(3,3))
        bad=copy.deepcopy(usage)
        bad["Positions"].append(pos(10,len(bad["Targets"])-1,"Read"))
        with self.assertRaises(ValueError):compare(oracle,bad)
        for field,value in (("Indexer",False),("RequiredParameters",False),("GetterMetadataToken",0x17000010),
                             ("NominalParameters",[0]),("DocumentationId","P:Example.Type.Item")):
            bad=copy.deepcopy(usage)
            bad["Catalog"]["Members"][-2][field]=value
            bad["Targets"]=list(bad["Catalog"]["Members"])
            with self.assertRaises(ValueError):compare(oracle,bad)
        bad=copy.deepcopy(usage);bad["Catalog"]["Indexers"]=False
        with self.assertRaises(ValueError):compare(oracle,bad)

    def test_nonpublic_indexer_competitor_never_emitted(self):
        oracle,usage,pos=fixture()
        base=usage["Catalog"]["Members"][2]
        public=dict(base, MetadataName="Item", MetadataToken=0x17000009,
                    DocumentationId="P:Example.Type.Item(System.Int32)", ParameterTypes=["System.Int32"],
                    Indexer=True,RequiredParameters=True,NominalParameters=[],GetterMetadataToken=0x06000010,
                    SetterMetadataToken=0x06000011)
        hidden=dict(public,MetadataToken=0x1700000a,GetterIsPublic=False,
                    DocumentationId="P:Example.Type.Item(System.String,System.String)",
                    ParameterTypes=["System.String","System.String"],GetterMetadataToken=0x06000012,
                    SetterMetadataToken=0x06000013)
        oracle_ref=oracle["Targets"][0]["DefiningReference"]
        oracle["Targets"] += [dict(row,DefiningReference=oracle_ref,Attribution="exact_definition_reference")
                              for row in (public,hidden)]
        oracle["Positions"] += [pos(9,len(oracle["Targets"])-2,"ReadWrite"),pos(10,len(oracle["Targets"])-1,"Read")]
        usage["Catalog"]["Indexers"]=True
        usage["Catalog"]["Members"] += [public,hidden]
        usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"].append(pos(9,len(usage["Targets"])-2,"ReadWrite"))
        result=compare(oracle,usage)
        self.assertEqual(result["matched"],3)
        bad=copy.deepcopy(usage);bad["Positions"].append(pos(10,len(bad["Targets"])-1,"Read"))
        with self.assertRaises(ValueError):compare(oracle,bad)
        hidden.update(ParameterTypes=["System.String"],DocumentationId="P:Example.Type.Item(System.String)")
        usage["Targets"]=list(usage["Catalog"]["Members"])
        with self.assertRaises(ValueError):compare(oracle,usage)

    def test_nested_indexer_metadata_owner_and_documentation_id(self):
        oracle,usage,pos=fixture()
        base=usage["Catalog"]["Members"][2]
        indexer=dict(base,MetadataOwner="Example.Outer+Nested",MetadataName="Item",MetadataToken=0x17000009,
                     DocumentationId="P:Example.Outer.Nested.Item(System.Int32)",ParameterTypes=["System.Int32"],
                     Indexer=True,RequiredParameters=True,NominalParameters=[],GetterMetadataToken=0x06000010,
                     SetterMetadataToken=0x06000011,DeclaringNestedTypeToken=0x02000003,
                     EnclosingTypeTokens=[0x02000002])
        oracle["Targets"].append(dict(indexer,DefiningReference=oracle["Targets"][0]["DefiningReference"],
                                      Attribution="exact_definition_reference"))
        oracle["Positions"].append(pos(9,len(oracle["Targets"])-1,"Read"))
        usage["Catalog"].update(Indexers=True,NominalProperties=True)
        usage["Catalog"]["Members"].append(indexer)
        usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"].append(pos(9,len(usage["Targets"])-1,"Read"))
        result=compare(oracle,usage)
        self.assertEqual(result["matched"],3)
        for field,value in (("DocumentationId","P:Example.Outer+Nested.Item(System.Int32)"),
                            ("EnclosingTypeTokens",[0x02000003]),("EnclosingTypeTokens",[]),
                            ("DeclaringNestedTypeToken",0x17000003)):
            bad=copy.deepcopy(usage);bad["Catalog"]["Members"][-1][field]=value
            bad["Targets"]=list(bad["Catalog"]["Members"])
            with self.assertRaises(ValueError):compare(oracle,bad)
        bad=copy.deepcopy(usage);bad["Catalog"]["NominalProperties"]=False
        with self.assertRaises(ValueError):compare(oracle,bad)

    def test_generic_definition_property_requires_exact_opt_in_and_type_token(self):
        oracle,usage,pos=fixture()
        owner="System.Collections.Generic.List"+chr(96)+"1"
        base=usage["Catalog"]["Members"][2]
        row=dict(base,MetadataOwner=owner,MetadataName="Count",MetadataToken=0x17000009,
                 DocumentationId="P:"+owner+".Count",ParameterTypes=[],ReturnType="System.Int32",
                 GenericOwnerArity=1,DeclaringTypeToken=0x02000001,GetterMetadataToken=0x06000010,
                 SetterMetadataToken=None,SetterIsPublic=None)
        oracle["Targets"].append(dict(row,DefiningReference=oracle["Targets"][0]["DefiningReference"],
                                      Attribution="exact_definition_reference"))
        oracle["Positions"].append(pos(9,len(oracle["Targets"])-1,"Read"))
        usage["Catalog"]["GenericProperties"]=True
        usage["Catalog"]["Members"].append(row)
        usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"].append(pos(9,len(usage["Targets"])-1,"Read"))
        self.assertEqual(compare(oracle,usage)["matched"],3)
        for field,value in (("GenericOwnerArity",2),("DeclaringTypeToken",0x06000001),("ReturnType","!0"),
                             ("ParameterTypes",["System.Int32"]),("MetadataName","Other"),("IsStatic",True)):
            bad=copy.deepcopy(usage);bad["Catalog"]["Members"][-1][field]=value
            bad["Targets"]=list(bad["Catalog"]["Members"])
            with self.assertRaises(ValueError):compare(oracle,bad)
        bad=copy.deepcopy(usage);bad["Catalog"]["GenericProperties"]=False
        with self.assertRaises(ValueError):compare(oracle,bad)

    def test_coanchor_proof_validated_without_ordinary_behavior_change(self):
        oracle,usage,pos=fixture()
        base=usage["Catalog"]["Members"][2]
        first=dict(base,MetadataOwner="Example.Inner",MetadataName="Item",MetadataToken=0x17000009,
                   DocumentationId="P:Example.Inner.Item(System.Int32)",ParameterTypes=["System.Int32"],
                   ReturnType="System.Int32",Indexer=True,RequiredParameters=True,NominalParameters=[],
                   GetterMetadataToken=0x06000010,SetterMetadataToken=0x06000011)
        second=dict(first,MetadataOwner="Example.Outer",MetadataToken=0x1700000a,
                    DocumentationId="P:Example.Outer.Item(System.Int32)",GetterMetadataToken=0x06000012,
                    SetterMetadataToken=0x06000013)
        oracle_ref=oracle["Targets"][0]["DefiningReference"]
        oracle["Targets"]=[dict(row,DefiningReference=oracle_ref,Attribution="exact_definition_reference")
                           for row in (first,second)]
        oracle["Positions"]=[pos(9,0,"Read"),pos(9,1,"Write")]
        usage["Catalog"]["Members"]=[first,second];usage["Catalog"]["Unresolved"]=[]
        usage["Catalog"]["Indexers"]=True;usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"]=[pos(9,0,"Read"),pos(9,1,"Write")]
        usage["IndexerCoanchors"]=[{"File":"Case.cs","Line":9,"Column":3,"Spans":[
            {"TargetId":0,"Operation":"Read","EndLine":9,"EndColumn":7},
            {"TargetId":1,"Operation":"Write","EndLine":9,"EndColumn":12}]}]
        self.assertEqual(compare(oracle,usage)["matched"],2)
        for mutation in ("missing","duplicate","span","inner_write","wrong_target","extra"):
            bad=copy.deepcopy(usage)
            if mutation=="missing":bad.pop("IndexerCoanchors")
            elif mutation=="duplicate":bad["IndexerCoanchors"].append(copy.deepcopy(bad["IndexerCoanchors"][0]))
            elif mutation=="span":bad["IndexerCoanchors"][0]["Spans"][1]["EndColumn"]=7
            elif mutation=="inner_write":bad["IndexerCoanchors"][0]["Spans"][0]["Operation"]="Write"
            elif mutation=="wrong_target":bad["IndexerCoanchors"][0]["Spans"][1]["TargetId"]=0
            else:bad["Positions"].pop()
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):compare(oracle,bad)

    def test_generic_owner_method_requires_exact_var_slots_and_method_doc(self):
        oracle,usage,pos=fixture()
        owner="System.Collections.Generic.List"+chr(96)+"1"
        row=dict(usage["Catalog"]["Members"][0],MetadataOwner=owner,MetadataName="Add",MetadataToken=0x06000009,
                 DocumentationId="M:"+owner+".Add("+chr(96)+"0)",ParameterTypes=["!0"],OwnerParameterSlots=[0],
                 ReturnType="System.Void",RequiredParameters=True,GenericOwnerArity=1,DeclaringTypeToken=0x02000001)
        oracle["Targets"].append(dict(row,DefiningReference=oracle["Targets"][0]["DefiningReference"],
                                      Attribution="exact_definition_reference"))
        oracle["Positions"].append(pos(9,len(oracle["Targets"])-1,"Invocation"))
        usage["Catalog"]["GenericMethods"]=True
        usage["Catalog"]["Members"].append(row)
        usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"].append(pos(9,len(usage["Targets"])-1,"Invocation"))
        self.assertEqual(compare(oracle,usage)["matched"],3)
        for field,value in (("OwnerParameterSlots",[1]),("ParameterTypes",["!!0"]),("GenericOwnerArity",2),
                             ("RequiredParameters",False),("DeclaringTypeToken",0x06000001),
                             ("DocumentationId","M:"+owner+".Add(!0)"),("LinqExtension",True)):
            bad=copy.deepcopy(usage);bad["Catalog"]["Members"][-1][field]=value
            bad["Targets"]=list(bad["Catalog"]["Members"])
            with self.assertRaises(ValueError):compare(oracle,bad)
        bad=copy.deepcopy(usage);bad["Catalog"]["GenericMethods"]=False
        with self.assertRaises(ValueError):compare(oracle,bad)

    def test_exact_linq_extension_group_and_generic_method_identity(self):
        oracle,usage,pos=fixture()
        tick=chr(96)*2
        seq="System.Collections.Generic.IEnumerable{"+tick+"0}"
        predicate="System.Func{"+tick+"0,System.Boolean}"
        indexed="System.Func{"+tick+"0,System.Int32,System.Boolean}"
        base=usage["Catalog"]["Members"][0]
        one=dict(base,MetadataOwner="System.Linq.Enumerable",MetadataName="Where",MetadataToken=0x06000009,
                 DocumentationId="M:System.Linq.Enumerable.Where"+tick+"1("+seq+","+predicate+")",
                 ParameterTypes=[seq,predicate],ReturnType=seq,LinqExtension=True,PredicateArity=1,
                 GenericArity=1,IsExtension=True,IsStatic=True,RequiredParameters=True)
        two=dict(one,MetadataToken=0x0600000a,PredicateArity=2,ParameterTypes=[seq,indexed],
                 DocumentationId="M:System.Linq.Enumerable.Where"+tick+"1("+seq+","+indexed+")")
        ref=oracle["Targets"][0]["DefiningReference"]
        oracle["Targets"] += [dict(row,DefiningReference=ref,Attribution="exact_definition_reference") for row in (one,two)]
        oracle["Positions"] += [pos(9,len(oracle["Targets"])-2,"Invocation"),pos(10,len(oracle["Targets"])-1,"Invocation")]
        usage["Catalog"]["LinqExtensions"]=True
        usage["Catalog"]["Members"] += [one,two]
        usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"].append(pos(9,len(usage["Targets"])-2,"Invocation"))
        result=compare(oracle,usage)
        self.assertEqual((result["matched"],result["missing_supported"]),(3,3))
        for field,value in (("PredicateArity",2),("GenericArity",2),("IsExtension",False),("IsStatic",False),
                             ("DocumentationId","M:System.Linq.Enumerable.Where"),("OwnerParameterSlots",[0])):
            bad=copy.deepcopy(usage);bad["Catalog"]["Members"][-2][field]=value
            bad["Targets"]=list(bad["Catalog"]["Members"])
            with self.assertRaises(ValueError):compare(oracle,bad)
        bad=copy.deepcopy(usage);bad["Catalog"]["Members"].pop();bad["Targets"]=list(bad["Catalog"]["Members"])
        with self.assertRaises(ValueError):compare(oracle,bad)
        bad=copy.deepcopy(usage);bad["Catalog"]["LinqExtensions"]=False
        with self.assertRaises(ValueError):compare(oracle,bad)
        bad_oracle=copy.deepcopy(oracle);bad_oracle["Targets"][-2]["IsExtension"]=False
        with self.assertRaises(ValueError):compare(bad_oracle,usage)

    def test_exact_select_and_where_groups_are_distinct(self):
        oracle,usage,pos=fixture()
        tick=chr(96)*2
        seq="System.Collections.Generic.IEnumerable{"+tick+"0}"
        result="System.Collections.Generic.IEnumerable{"+tick+"1}"
        base=usage["Catalog"]["Members"][0]
        rows=[]
        for operation,arity,projected,marker in (("Where",1,"System.Boolean","PredicateArity"),
                                                ("Select",2,tick+"1","ProjectionArity")):
            for selector_arity in (1,2):
                selector="System.Func{"+tick+"0,"+("System.Int32," if selector_arity==2 else "")+projected+"}"
                row=dict(base,MetadataOwner="System.Linq.Enumerable",MetadataName=operation,
                    MetadataToken=0x06000009+len(rows),DocumentationId="M:System.Linq.Enumerable."+operation+tick+str(arity)+"("+seq+","+selector+")",
                    ParameterTypes=[seq,selector],ReturnType=seq if operation=="Where" else result,LinqExtension=True,
                    GenericArity=arity,IsExtension=True,IsStatic=True,RequiredParameters=True)
                row[marker]=selector_arity
                rows.append(row)
        ref=oracle["Targets"][0]["DefiningReference"]
        first_oracle=len(oracle["Targets"]);first_usage=len(usage["Catalog"]["Members"])
        oracle["Targets"] += [dict(row,DefiningReference=ref,Attribution="exact_definition_reference") for row in rows]
        oracle["Positions"] += [pos(9+i,first_oracle+i,"Invocation") for i in range(4)]
        usage["Catalog"]["LinqExtensions"]=True
        usage["Catalog"]["Members"] += rows
        usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"] += [pos(9+i,first_usage+i,"Invocation") for i in range(4)]
        self.assertEqual(compare(oracle,usage)["wrong"],0)
        for field,value in (("GenericArity",1),("ReturnType",seq),("ProjectionArity",3),("PredicateArity",1)):
            bad=copy.deepcopy(usage);bad["Catalog"]["Members"][-2][field]=value;bad["Targets"]=list(bad["Catalog"]["Members"])
            with self.assertRaises(ValueError):compare(oracle,bad)
        bad_oracle=copy.deepcopy(oracle);bad_oracle["Targets"][-2]["GenericArity"]=1
        with self.assertRaises(ValueError):compare(bad_oracle,usage)

    def test_generic_indexer_preserves_original_key_result_slots_and_accessor_identity(self):
        oracle,usage,pos=fixture()
        owner="System.Collections.Generic.Dictionary"+chr(96)+"2"
        base=usage["Catalog"]["Members"][2]
        row=dict(base,MetadataOwner=owner,MetadataName="Item",MetadataToken=0x17000009,
                 DocumentationId="P:"+owner+".Item("+chr(96)+"0)",ParameterTypes=["!0"],ReturnType="!1",
                 Indexer=True,GenericIndexer=True,RequiredParameters=True,NominalParameters=[],
                 GenericOwnerArity=2,DeclaringTypeToken=0x02000001,OwnerParameterSlots=[0],OwnerReturnSlot=1,
                 GetterMetadataToken=0x06000010,SetterMetadataToken=0x06000011)
        oracle["Targets"].append(dict(row,DefiningReference=oracle["Targets"][0]["DefiningReference"],
                                      Attribution="exact_definition_reference"))
        oracle["Positions"] += [pos(9,len(oracle["Targets"])-1,"Read"),pos(10,len(oracle["Targets"])-1,"Write")]
        usage["Catalog"]["Indexers"]=True;usage["Catalog"]["GenericIndexers"]=True
        usage["Catalog"]["Members"].append(row);usage["Targets"]=list(usage["Catalog"]["Members"])
        usage["Positions"] += [pos(9,len(usage["Targets"])-1,"Read"),pos(10,len(usage["Targets"])-1,"Write")]
        self.assertEqual(compare(oracle,usage)["matched"],4)
        for field,value in (("OwnerParameterSlots",[1]),("OwnerReturnSlot",0),("ReturnType","!!1"),
                             ("GenericIndexer",False),("GenericOwnerArity",1),("NominalParameters",[0]),
                             ("DeclaringTypeToken",0x0600001),("DocumentationId","P:"+owner+".Item(!0)")):
            bad=copy.deepcopy(usage);bad["Catalog"]["Members"][-1][field]=value
            bad["Targets"]=list(bad["Catalog"]["Members"])
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):compare(oracle,bad)
        bad=copy.deepcopy(usage);bad["Catalog"]["GenericIndexers"]=False
        with self.assertRaises(ValueError):compare(oracle,bad)

    def test_empty_emissions_and_zero_supported_not_vacuous_precision(self):
        oracle,usage,_=fixture()
        usage["Positions"]=[]
        result=compare(oracle,usage)
        self.assertIsNone(result["verified_precision"])
        self.assertEqual(result["supported_recall"],0)
        usage["Targets"]=usage["Catalog"]["Members"]=[]
        result=compare(oracle,usage)
        self.assertIsNone(result["supported_recall"])
        self.assertIsNone(result["verified_precision"])

if __name__ == "__main__":
    unittest.main()
