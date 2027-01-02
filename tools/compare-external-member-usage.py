"""Compare independently generated bounded Python external usages with a Roslyn oracle.

No name-only joins, source reads, or default index mutation. This is an exact
reference-binary identity comparison, not full external FindUsage parity.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
import uuid


EXACT_ORACLE = {"exact_definition_reference", "exact_definition_reference_with_forwarders"}
SUPPORTED_OPERATIONS = {"Method": {"Invocation"}, "Property": {"Read", "Write", "ReadWrite"}}
SHA = re.compile(r"[0-9a-fA-F]{64}\Z")
COMMIT = re.compile(r"[0-9a-fA-F]{40}\Z")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def string(row, key):
    value = row.get(key)
    require(isinstance(value, str) and bool(value), f"Invalid {key}")
    return value


def sha(value, label):
    require(isinstance(value, str) and SHA.fullmatch(value), f"Invalid {label}")
    return value.lower()


def mvid(value):
    require(isinstance(value, str), "Invalid ModuleMvid")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as error:
        raise ValueError("Invalid ModuleMvid") from error
    require(str(parsed) == value.lower() and parsed.int != 0, "Invalid ModuleMvid")
    return str(parsed)


def rows(data, name):
    value = data.get(name)
    require(isinstance(value, list) and all(isinstance(row, dict) for row in value), f"Invalid {name}")
    return value


def reference_key(row, definition, *, oracle=False):
    require(isinstance(definition, dict), "Invalid DefiningReference")
    filename = string(definition, "FileName")
    require("/" not in filename and "\\" not in filename, "Reference file must be a basename")
    digest = sha(definition.get("Sha256"), "reference SHA256")
    module = mvid(row.get("ModuleMvid"))
    if oracle:
        require(module == mvid(definition.get("ModuleMvid")), "Defining reference module mismatch")
        require(definition.get("Kind") == "Assembly", "Unsupported reference kind")
    aliases = definition.get("Aliases")
    require(isinstance(aliases, list) and bool(aliases) and
            all(isinstance(a, str) and a for a in aliases) and len(set(aliases)) == len(aliases), "Invalid reference aliases")
    embed = definition.get("EmbedInteropTypes")
    require(type(embed) is bool, "Invalid EmbedInteropTypes")
    return (string(row, "AssemblyIdentity"), filename, digest, module, tuple(sorted(aliases)), embed)


def identity(row, *, oracle=False):
    ref = reference_key(row, row.get("DefiningReference"), oracle=oracle)
    kind = string(row, "Kind")
    token = row.get("MetadataToken")
    tag = {"Method": 0x06, "Property": 0x17}.get(kind)
    require(tag is not None and type(token) is int and token >> 24 == tag and token & 0xffffff,
            "Invalid metadata token/kind")
    return (ref[2], ref[3], token, kind, string(row, "MetadataOwner")), ref


def constructor_row(row):
    return row.get("Kind") == "Method" and row.get("MetadataName") == ".ctor"


def validate_constructor(row):
    """Explicit constructor proof is isolated from ordinary method Read."""
    if not constructor_row(row):
        require(row.get("Constructor") is not True, "Constructor flag on non-constructor target")
        return
    arguments = row.get("ParameterTypes")
    nominal = row.get("NominalParameters")
    require(row.get("Constructor") is True and row.get("RequiredParameters") is True and
            row.get("IsStatic") is False and row.get("ReturnType") == "System.Void" and
            isinstance(arguments, list) and all(isinstance(value, str) and value for value in arguments) and
            isinstance(nominal, list) and all(type(index) is int and 0 <= index < len(arguments) for index in nominal)
            and nominal == sorted(set(nominal)), "Invalid exact constructor proof")
    doc = "M:" + string(row, "MetadataOwner") + ".#ctor"
    if arguments:
        doc += "(" + ",".join(arguments) + ")"
    require(row.get("DocumentationId") == doc, "Constructor documentation identity mismatch")


INDEXER_INTRINSICS = frozenset({
    "System.Boolean", "System.Char", "System.SByte", "System.Byte", "System.Int16",
    "System.UInt16", "System.Int32", "System.UInt32", "System.Int64", "System.UInt64",
    "System.Single", "System.Double", "System.String", "System.Object", "System.IntPtr",
    "System.UIntPtr",
})
INDEXER_SCALAR_PROOF = INDEXER_INTRINSICS - {"System.IntPtr", "System.UIntPtr"}


def validate_indexer(row, catalog):
    """Do not reinterpret an arbitrary parameterized property as an indexer."""
    marked = row.get("Indexer") is True
    generic = row.get("GenericIndexer") is True
    if "GetterIsPublic" in row:
        require(row["GetterIsPublic"] is False and row.get("Kind") == "Property" and marked and not generic,
                "Invalid non-public indexer competitor evidence")
    if row.get("Kind") != "Property":
        require(not marked and not generic, "Indexer flag on non-property target")
        return
    parameters = row.get("ParameterTypes")
    # Older ordinary property rows may omit ParameterTypes in validation
    # fixtures; only parameterized PropertyDef targets use this proof.
    if not marked and parameters in (None, []):
        require(not generic and "OwnerReturnSlot" not in row, "Unexpected generic indexer proof")
        return
    require(marked and catalog.get("Indexers") is True and
            row.get("RequiredParameters") is True and row.get("IsStatic") is False and
            isinstance(parameters, list) and bool(parameters) and
            all(isinstance(value, str) and value for value in parameters), "Invalid exact indexer proof")
    nominal = row.get("NominalParameters")
    displayed = list(parameters)
    if generic:
        arity=row.get("GenericOwnerArity")
        slots=row.get("OwnerParameterSlots")
        result=row.get("ReturnType")
        result_slot=row.get("OwnerReturnSlot")
        require(catalog.get("GenericIndexers") is True and row.get("MetadataName")=="Item" and
                type(arity) is int and 1<=arity<=8 and isinstance(slots,list) and len(slots)==len(parameters) and
                nominal==[] and "OwnerReturnSlot" in row and "ReturnTypeIdentity" not in row,
                "Invalid exact generic indexer owner-slot proof")
        displayed=[]
        for parameter,slot in zip(parameters,slots):
            if slot is None:
                require(parameter in INDEXER_INTRINSICS,"Unsupported ordinary generic indexer key")
                displayed.append(parameter)
            else:
                require(type(slot) is int and 0<=slot<arity and parameter=="!"+str(slot),"Invalid generic indexer owner VAR key")
                displayed.append(chr(96)+str(slot))
        require(result_slot is None and result in INDEXER_INTRINSICS or
                type(result_slot) is int and 0<=result_slot<arity and result=="!"+str(result_slot),
                "Invalid generic indexer owner VAR result")
    else:
        require("GenericIndexer" not in row and "OwnerParameterSlots" not in row and "OwnerReturnSlot" not in row,
                "Unexpected owner VAR proof on ordinary indexer")
        require(isinstance(nominal, list) and all(type(i) is int and 0 <= i < len(parameters) for i in nominal)
                and nominal == sorted(set(nominal)) and nominal == [i for i,value in enumerate(parameters)
                                                                  if value not in INDEXER_INTRINSICS],
                "Invalid nominal indexer parameter evidence")
        require(all(re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", parameters[i], re.ASCII) and
                    parameters[i] != "System.Void" for i in nominal), "Unsupported nominal indexer key")
    owner = string(row, "MetadataOwner")
    if "+" in owner:
        # MetadataOwner uses CLR nested names while Roslyn documentation
        # IDs use dots. Permit this only for a proved nominal nested
        # declaration, not a general name-normalization fallback.
        token, parents = row.get("DeclaringNestedTypeToken"), row.get("EnclosingTypeTokens")
        def type_token(value):
            return type(value) is int and value >> 24 == 2 and bool(value & 0xffffff)
        require(catalog.get("NominalProperties") is True and
                re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\+[A-Za-z_]\w*)+", owner, re.ASCII) and
                type_token(token) and isinstance(parents, list) and len(parents) == owner.count("+") and
                all(type_token(p) for p in parents) and len(set(parents + [token])) == len(parents) + 1,
                "Invalid exact nested indexer declaring identity")
    require(row.get("DocumentationId") == "P:" + owner.replace("+", ".") + "." +
            string(row, "MetadataName") + "(" + ",".join(displayed) + ")", "Indexer documentation identity mismatch")
    getter, setter = row.get("GetterMetadataToken"), row.get("SetterMetadataToken")
    def accessor_token(value):
        return type(value) is int and value >> 24 == 6 and bool(value & 0xffffff)
    require(accessor_token(getter) and (setter is None or accessor_token(setter) and setter != getter)
            and (row.get("SetterIsPublic") is None if setter is None else type(row.get("SetterIsPublic")) is bool),
            "Invalid exact indexer accessor tokens")


def validate_nested_method(row, catalog, catalog_refs):
    if row.get("Kind")!="Method" or "+" not in string(row,"MetadataOwner"):
        require("NestedMethod" not in row and "NominalParameterIdentity" not in row,
                "Nested method proof on unsupported declaration")
        return
    owner=string(row,"MetadataOwner")
    token,parents=row.get("DeclaringNestedTypeToken"),row.get("EnclosingTypeTokens")
    formal=row.get("NominalParameterIdentity")
    def type_token(value):
        return type(value) is int and value >> 24 == 2 and bool(value & 0xffffff)
    require(catalog.get("NestedMethods") is True and catalog.get("NominalProperties") is True and
            row.get("NestedMethod") is True and row.get("IsStatic") is False and row.get("RequiredParameters") is True and
            row.get("ReturnType")=="System.Void" and
            re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\+[A-Za-z_]\w*)+",owner,re.ASCII) and
            type_token(token) and isinstance(parents,list) and len(parents)==owner.count("+") and
            all(type_token(p) for p in parents) and len(set(parents+[token]))==len(parents)+1 and
            isinstance(formal,dict) and formal.get("Attribution")=="exact" and formal.get("TypeKind")=="class" and
            type_token(formal.get("MetadataToken")) and
            re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*",string(formal,"MetadataOwner"),re.ASCII) and
            row.get("ParameterTypes")==[formal["MetadataOwner"]],
            "Invalid exact nested nominal method evidence")
    ref=reference_key(formal,formal.get("DefiningReference"))
    require(ref in catalog_refs and not ref[-1] and "global" in ref[-2],
            "Nested method formal does not match exact reference")
    require(row.get("DocumentationId")=="M:"+owner.replace("+",".")+"."+string(row,"MetadataName")+
            "("+formal["MetadataOwner"]+")","Nested method documentation identity mismatch")


GENERIC_PROPERTY_OWNER = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*" + chr(96) + r"([1-8])\Z", re.ASCII)


def validate_generic_property(row, catalog):
    """Only explicitly opted-in exact generic definition property/method proof."""
    owner = string(row, "MetadataOwner")
    arity = GENERIC_PROPERTY_OWNER.fullmatch(owner)
    marked = "GenericOwnerArity" in row or "DeclaringTypeToken" in row
    if not arity and not marked and chr(96) not in owner:
        require(not any(k in row for k in ("OwnerParameterSlots","OwnerReturnSlot","GenericIndexer")), "Owner VAR proof on non-generic target")
        return
    require(arity is not None and marked and type(row.get("GenericOwnerArity")) is int and
            row["GenericOwnerArity"] == int(arity[1]) and row.get("IsStatic") is False,
            "Invalid exact generic owner proof")
    token = row.get("DeclaringTypeToken")
    require(type(token) is int and token >> 24 == 2 and bool(token & 0xffffff),
            "Invalid generic declaring TypeDef token")
    if constructor_row(row):
        require(owner=="System.Collections.Generic.List`1" and catalog.get("GenericMethods") is True and
                catalog.get("ConstructorArity") is True and row.get("ParameterTypes")==[] and
                row.get("OwnerParameterSlots")==[] and row.get("ConstructorArityBlockers") and
                not any(k in row for k in ("Indexer","GenericIndexer","OwnerReturnSlot","ReturnTypeIdentity")),
                "Invalid exact generic zero-argument constructor proof")
        return
    if row.get("GenericIndexer") is True:
        require(catalog.get("GenericIndexers") is True and catalog.get("Indexers") is True and
                row.get("Kind")=="Property" and row.get("Indexer") is True and row.get("RequiredParameters") is True and
                row.get("MetadataName")=="Item" and row.get("Constructor") is not True,
                "Invalid generic indexer declaring TypeDef proof")
        # Exact slot alignment, original doc ID and accessor tokens were
        # independently validated by validate_indexer above.
        return
    if row.get("Kind") == "Method":
        require(catalog.get("GenericMethods") is True and row.get("MetadataName") in ("Add","Remove","Contains") and
                row.get("RequiredParameters") is True and row.get("Constructor") is not True and
                row.get("Indexer") is not True and row.get("LinqExtension") is not True and
                row.get("ReturnType") in (INDEXER_SCALAR_PROOF | {"System.Void"}),
                "Invalid exact generic ordinary method proof")
        parameters,slots = row.get("ParameterTypes"),row.get("OwnerParameterSlots")
        require(isinstance(parameters,list) and isinstance(slots,list) and len(parameters)==len(slots),
                "Invalid generic owner parameter slots")
        displayed=[]
        for parameter,slot in zip(parameters,slots):
            if slot is None:
                require(parameter in INDEXER_SCALAR_PROOF,"Unsupported ordinary generic method parameter")
                displayed.append(parameter)
            else:
                require(type(slot) is int and 0<=slot<row["GenericOwnerArity"] and parameter=="!"+str(slot),
                        "Invalid generic owner VAR slot")
                displayed.append(chr(96)+str(slot))
        doc="M:"+owner+"."+row["MetadataName"]
        if displayed:
            doc+="("+",".join(displayed)+")"
        require(row.get("DocumentationId")==doc,"Generic definition method documentation identity mismatch")
        return
    require(catalog.get("GenericProperties") is True and row.get("Kind") == "Property" and
            row.get("MetadataName") in ("Count", "Capacity") and row.get("ParameterTypes") == [] and
            row.get("ReturnType") in INDEXER_INTRINSICS and "ReturnTypeIdentity" not in row and
            "OwnerParameterSlots" not in row and row.get("Indexer") is not True and row.get("Constructor") is not True,
            "Invalid exact generic scalar property proof")
    require(row.get("DocumentationId") == "P:" + owner + "." + row["MetadataName"],
            "Generic definition property documentation identity mismatch")
    getter, setter = row.get("GetterMetadataToken"), row.get("SetterMetadataToken")
    def accessor(value):
        return type(value) is int and value >> 24 == 6 and bool(value & 0xffffff)
    require(accessor(getter) and (setter is None or accessor(setter) and setter != getter) and
            (row.get("SetterIsPublic") is None if setter is None else type(row.get("SetterIsPublic")) is bool),
            "Invalid generic property accessor tokens")


def validate_linq_extension(row, catalog):
    """Independently verify exact Enumerable.Where and Select generic signatures."""
    marked=any(field in row for field in ("LinqExtension","PredicateArity","ProjectionArity","GenericArity","IsExtension"))
    if not marked:
        return None
    operation=row.get("MetadataName")
    require(operation in ("Where","Select"),"Unsupported exact LINQ extension group")
    generic_arity=1 if operation=="Where" else 2
    arity_field="PredicateArity" if operation=="Where" else "ProjectionArity"
    other_field="ProjectionArity" if operation=="Where" else "PredicateArity"
    require(catalog.get("LinqExtensions") is True and row.get("LinqExtension") is True and
            row.get("MetadataOwner")=="System.Linq.Enumerable" and
            row.get("Kind")=="Method" and row.get("IsStatic") is True and row.get("IsExtension") is True and
            row.get("RequiredParameters") is True and type(row.get("GenericArity")) is int and row["GenericArity"]==generic_arity and
            type(row.get(arity_field)) is int and row[arity_field] in (1,2) and other_field not in row and
            not any(field in row for field in ("GenericOwnerArity","DeclaringTypeToken","OwnerParameterSlots",
                                               "Constructor","Indexer","NominalParameters","ReturnTypeIdentity",
                                               "SelfTypeToken","SelfTypeKind","GenericIndexer","OwnerReturnSlot")),
            "Invalid exact LINQ extension proof")
    tick=chr(96)*2
    enumerable="System.Collections.Generic.IEnumerable{"+tick+"0}"
    projected="System.Boolean" if operation=="Where" else tick+"1"
    result=enumerable if operation=="Where" else "System.Collections.Generic.IEnumerable{"+projected+"}"
    selector="System.Func{"+tick+"0,"+("System.Int32," if row[arity_field]==2 else "")+projected+"}"
    require(row.get("ReturnType")==result and row.get("ParameterTypes")==[enumerable,selector] and
            row.get("DocumentationId")=="M:System.Linq.Enumerable."+operation+tick+str(generic_arity)+"("+enumerable+","+selector+")",
            "Invalid exact LINQ signature/documentation identity")
    return operation,row[arity_field]


def validate_coanchor_proof(usage, targets):
    """Use the shared strict sidecar validator only for coanchor evidence.

    Ordinary comparator behavior is unchanged. A multiple-edge anchor
    involving an indexer cannot avoid validation by dropping its evidence.
    The producer verifies actual AST nesting; offline comparison revalidates
    the exact serialized span/edge proof, never reads source or trusts names.
    """
    arity_proof = ('ConstructorArity' in usage.get('Catalog', {}) or
                   'AttributeConstructors' in usage.get('Catalog', {}) or
                   'ConstructorEnumTypes' in usage.get('Catalog', {}) or
                   any('ConstructorArityBlockers' in row for row in targets))
    if not arity_proof and "IndexerCoanchors" not in usage and usage.get("Catalog", {}).get("Indexers") is not True:
        return
    coordinates = set()
    indexer_coordinates = set()
    needs_validation = arity_proof or "IndexerCoanchors" in usage
    for row in rows(usage, "Positions"):
        key, target_id = position(row, len(targets))
        coordinate = key[:3]
        indexer = targets[target_id].get("Indexer") is True
        if coordinate in coordinates and (indexer or coordinate in indexer_coordinates):
            needs_validation = True
        coordinates.add(coordinate)
        if indexer:
            indexer_coordinates.add(coordinate)
    if needs_validation:
        # The tool is standalone and the legacy comparator does not import
        # the binder. Load the shared validator only for the explicit proof.
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from csharp_external_usage import validate_sidecar
        validate_sidecar(usage)


def valid_operation(row, operation, *, oracle=False):
    if constructor_row(row):
        # Roslyn records explicit object creation as constructor Read at
        # the new keyword. Unknown/attribute artifacts remain separate.
        return (operation == "Read" and row.get("IsStatic") is False and
                (oracle and row.get("GenericArity") == 0 and row.get("IsExtension") is False or
                 not oracle and row.get("Constructor") is True))
    return operation in SUPPORTED_OPERATIONS.get(row.get("Kind"), set())


def position(row, target_count):
    file = string(row, "File")
    path = PurePosixPath(file)
    require(path.parts and not path.is_absolute() and path.as_posix() == file and "\\" not in file and
            ":" not in file and not any(part in (".", "..") for part in path.parts), "Invalid position file")
    line, column, target = (row.get(key) for key in ("Line", "Column", "TargetId"))
    require(type(line) is int and line >= 1 and type(column) is int and column >= 1, "Invalid position coordinate")
    require(type(target) is int and 0 <= target < target_count, "Invalid position target")
    return (file, line, column, string(row, "Operation")), target


def describe(key, target=None):
    file, line, column, operation = key
    result = {"file": file, "line": line, "column": column, "operation": operation}
    if target is not None:
        digest, module, token, kind, owner = target
        result["identity"] = {"reference_sha256": digest, "module_mvid": module,
                              "metadata_token": token, "kind": kind, "metadata_owner": owner}
    return result


def compare(oracle, usage, manifest, *, manifest_sha256, limit=20, detail_hook=None):
    require(type(limit) is int and limit >= 0, "Invalid example limit")
    require(isinstance(oracle, dict) and oracle.get("Schema") == 1, "Unsupported oracle schema")
    require(isinstance(usage, dict) and usage.get("Format") == "ExternalMemberUsage/v1", "Unsupported usage schema")
    require(usage.get("Coverage") == "bounded_explicit_proof", "Unknown usage coverage")
    for field in ("Project", "SourceCommit", "SourceFingerprint", "CompilationFingerprint"):
        expected = string(oracle, field)
        actual = string(usage, field)
        require(expected == actual, f"{field} mismatch")
        if field == "SourceCommit":
            require(COMMIT.fullmatch(expected), "Invalid SourceCommit")
        if field in ("SourceFingerprint", "CompilationFingerprint"):
            sha(expected, field)
    require(sha(oracle.get("RoslynManifestSha256"), "Roslyn manifest SHA256") ==
            sha(manifest_sha256, "provided Roslyn manifest SHA256"), "Roslyn manifest hash mismatch")
    require(isinstance(manifest, dict) and manifest.get("Format") == 2 and
            manifest.get("Engine") == "Roslyn" and manifest.get("AnalysisLevel") == "Semantic" and
            manifest.get("IsDirty") is False and not manifest.get("CompilerErrors") and
            not manifest.get("WorkspaceDiagnostics"), "Expected clean semantic Roslyn manifest")
    for field in ("Project", "SourceCommit", "SourceFingerprint", "CompilationFingerprint"):
        require(manifest.get(field) == oracle[field], f"Roslyn manifest {field} mismatch")
    options = manifest.get("CSharpOptions")
    require(isinstance(options, dict) and options.get("UnmappedTrees") == 0, "Missing uniform mapped compiler inputs")
    def symbols(values):
        require(isinstance(values, list) and all(isinstance(v, str) and v for v in values) and
                len(set(values)) == len(values), "Invalid preprocessor symbol list")
        return set(values)
    require(symbols(options.get("PreprocessorSymbols")) == symbols(usage.get("DefineConstants")),
            "Compiler preprocessor symbols differ")
    manifest_sources = [string(row, "Path") for row in rows(options, "Sources")]
    usage_sources = usage.get("SourceFiles")
    require(isinstance(usage_sources, list) and all(isinstance(p, str) and p for p in usage_sources) and
            len(set(usage_sources)) == len(usage_sources) and len(set(manifest_sources)) == len(manifest_sources)
            and set(usage_sources) == set(manifest_sources), "Compiler source inventories differ")
    source_files = set(usage_sources)
    sha(oracle.get("CompilerInputKey"), "oracle compiler input key")

    def physical_ref(ref):
        require(isinstance(ref, dict), "Compiler reference lacks physical file evidence")
        filename = string(ref, "FileName")
        require("/" not in filename and "\\" not in filename, "Reference name must be a basename")
        aliases = ref.get("Aliases")
        require(isinstance(aliases, list) and bool(aliases) and
                all(isinstance(a, str) and a for a in aliases) and len(set(aliases)) == len(aliases), "Invalid reference aliases")
        require(type(ref.get("EmbedInteropTypes")) is bool, "Invalid EmbedInteropTypes")
        return filename, sha(ref.get("Sha256"), "physical reference SHA256"), tuple(sorted(aliases)), ref["EmbedInteropTypes"]

    oracle_refs, oracle_physical = set(), Counter()
    for row in rows(oracle, "ReferenceInputs"):
        ref = row.get("File")
        oracle_physical[physical_ref(ref)] += 1
        if row.get("Status") == "observed_reference_file":
            oracle_refs.add(reference_key({**row, "ModuleMvid": ref.get("ModuleMvid")}, ref, oracle=True))
    usage_physical = Counter(physical_ref(row) for row in rows(usage, "ReferenceInputs"))
    require(oracle_physical == usage_physical, "Complete compiler reference inventory/bytes/aliases differ")
    sha(usage.get("EvidenceSha256"), "Python evaluated evidence SHA256")

    catalog = usage.get("Catalog")
    require(isinstance(catalog, dict) and catalog.get("Format") == "ExternalMemberCatalog/v1", "Invalid independent catalog")
    catalog_ref_rows = [reference_key(row, row.get("DefiningReference")) for row in rows(catalog, "References")]
    catalog_refs = set(catalog_ref_rows)
    require(len(catalog_refs) == len(catalog_ref_rows) and catalog_refs <= oracle_refs,
            "Catalog reference bytes/identity/aliases differ from oracle")
    require(Counter((r[1], r[2], r[4], r[5]) for r in catalog_ref_rows) ==
            Counter({key:count for key,count in usage_physical.items() if "global" in key[2]}),
            "Catalog is not over the complete global reference inventory")
    if any("ForwardingChains" in row for row in catalog.get("Hierarchy", {}).get("Owners", {}).values()):
        sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
        from csharp_external_usage import validate_catalog
        validate_catalog(catalog)
        require(not any("global" not in key[2] for key in usage_physical),
                "Forwarded hierarchy proof cannot use alias-only reference universe")
    members = rows(catalog, "Members")
    targets = rows(usage, "Targets")
    require(targets == members, "Usage target universe differs from complete catalog members")
    catalog_ids, target_ids, seen_tokens = {}, [], set()
    generic_owner_tokens = {}
    generic_token_owners = {}
    linq_arities = {}
    linq_references = {}
    catalog_names = set()
    blocked_constructor_ids = set()
    for row in members:
        require(row.get("Attribution") == "exact", "Catalog target is not exact")
        validate_constructor(row)
        validate_indexer(row, catalog)
        validate_nested_method(row,catalog,catalog_refs)
        validate_generic_property(row, catalog)
        if ("ResourceObjectGroup" in row or "CultureTypeIdentity" in row or
                (row.get("MetadataOwner"),row.get("MetadataName"))==("System.Resources.ResourceManager","GetObject")):
            sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
            from csharp_external_resource_lookup import resource_row_shape
            require(catalog.get("NominalProperties") is True and resource_row_shape(row),
                    "Invalid exact ResourceManager.GetObject declaration")
            formal=row.get("CultureTypeIdentity")
            if formal is not None:
                formal_ref=reference_key(formal,formal.get("DefiningReference"))
                require(formal_ref in catalog_refs and not formal_ref[-1] and "global" in formal_ref[-2],
                        "ResourceManager.GetObject CultureInfo identity lacks eligible reference")
        linq=validate_linq_extension(row,catalog)
        if linq is not None:
            operation,arity=linq
            arities=linq_arities.setdefault(operation,set())
            require(arity not in arities,"Duplicate LINQ selector arity")
            arities.add(arity)
        key, ref = identity(row)
        if linq is not None:
            require(linq_references.setdefault(operation,ref)==ref,"LINQ group defining references differ")
        require(ref in catalog_refs and not ref[-1] and "global" in ref[-2], "Catalog target lacks eligible reference evidence")
        require(key not in catalog_ids and key[:4] not in seen_tokens, "Duplicate or ambiguous catalog identity")
        seen_tokens.add(key[:4])
        if "GenericOwnerArity" in row:
            owner_key = (key[0], key[1], key[4])
            prior = generic_owner_tokens.setdefault(owner_key, row["DeclaringTypeToken"])
            require(prior == row["DeclaringTypeToken"], "Conflicting generic declaring TypeDef evidence")
            type_key = (key[0], key[1], row["DeclaringTypeToken"])
            prior_owner = generic_token_owners.setdefault(type_key, key[4])
            require(prior_owner == key[4], "Generic declaring TypeDef attributed to multiple owners")
        catalog_ids[key] = row
        for blocker in row.get('ConstructorArityBlockers', ()):
            blocked_constructor_ids.add((key[0],key[1],blocker['MetadataToken'],'Method',key[4]))
        catalog_names.add((string(row, "MetadataOwner"), string(row, "MetadataName")))
        target_ids.append(key)
    trim_group=[r for r in members if (r.get("MetadataOwner"),r.get("MetadataName"))==("System.String","Trim")]
    if trim_group or any("TrimGroup" in r or "TrimGroupSize" in r for r in members):
        sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
        from csharp_external_trim import complete_trim_group
        require(all(r in trim_group for r in members if "TrimGroup" in r or "TrimGroupSize" in r) and complete_trim_group(trim_group),
                "Incomplete exact String.Trim overload group")
    resource_group=[r for r in members if (r.get("MetadataOwner"),r.get("MetadataName"))==("System.Resources.ResourceManager","GetObject")]
    if resource_group:
        sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
        from csharp_external_resource_lookup import complete_resource_group
        from csharp_external_usage import validate_catalog
        require(complete_resource_group(resource_group),"Incomplete exact ResourceManager.GetObject group")
        validate_catalog(catalog)
    nested_groups={(r["MetadataOwner"],r["MetadataName"]) for r in members if r.get("NestedMethod") is True}
    require(all(sum((r["MetadataOwner"],r["MetadataName"])==group for r in members)==1 for group in nested_groups),
            "Incomplete or conflicting exact nested method group")
    require(all(arities=={1,2} for arities in linq_arities.values()),"Incomplete exact LINQ extension overload group")
    unresolved_names = {}
    for row in rows(catalog, "Unresolved"):
        name = (string(row, "MetadataOwner"), string(row, "MetadataName"))
        require(name not in catalog_names, "Catalog member both supported and unresolved")
        require(name not in unresolved_names, "Duplicate unresolved catalog group")
        unresolved_names[name] = string(row, "Reason")

    oracle_targets = rows(oracle, "Targets")
    oracle_ids = []
    oracle_identity_rows = {}
    for row in oracle_targets:
        name = (string(row, "MetadataOwner"), string(row, "MetadataName"))
        attribution = string(row, "Attribution")
        if attribution not in EXACT_ORACLE:
            oracle_ids.append((None, "oracle_attribution_unverified", row))
            continue
        key, ref = identity(row, oracle=True)
        require(ref in oracle_refs, "Exact oracle target lacks observed defining reference")
        if key in oracle_identity_rows:
            old = oracle_identity_rows[key]
            require(old["MetadataName"] == name[1], "Conflicting exact oracle metadata names")
        oracle_identity_rows[key] = row
        if key in catalog_ids:
            member = catalog_ids[key]
            require(member["MetadataName"] == name[1] and member.get("DocumentationId") == row.get("DocumentationId")
                    and member.get("IsStatic") == row.get("IsStatic"), "Exact identity has conflicting metadata evidence")
            if member.get("LinqExtension") is True:
                require(type(row.get("GenericArity")) is int and row["GenericArity"]==member["GenericArity"] and row.get("IsExtension") is True,
                        "Exact LINQ oracle generic/extension identity mismatch")
            oracle_ids.append((key, "supported_exact_target", row))
        elif key in blocked_constructor_ids:
            require(constructor_row(row) and row.get('IsStatic') is False and
                    row.get('GenericArity')==0 and row.get('IsExtension') is False,
                    'Exact constructor arity blocker has conflicting oracle identity')
            oracle_ids.append((key,'catalog_constructor_arity_blocked',row))
        elif name in catalog_names:
            oracle_ids.append((key, "catalog_identity_not_matched", row))
        elif name in unresolved_names:
            oracle_ids.append((key, "catalog_group_unresolved", row))
        else:
            oracle_ids.append((key, "outside_requested_or_supported_catalog", row))

    # Join exact semantic position-target edges, not display strings or target
    # ordinal IDs from two independently ordered producers. Roslyn may publish
    # several original-definition-equivalent target IDs for constructed uses.
    expected, oracle_exact, unverified_positions = set(), defaultdict(set), set()
    oracle_known_coordinates = set()
    oracle_unknown_coordinates = set()
    oracle_classes = defaultdict(set)
    raw_oracle = rows(oracle, "Positions")
    detailed = [] if detail_hook is not None else None
    for row in raw_oracle:
        pos, target = position(row, len(oracle_targets))
        key, classification, info = oracle_ids[target]
        valid_op = valid_operation(info, pos[3], oracle=True)
        if not valid_op or key in catalog_ids and (catalog_ids[key].get("GetterIsPublic") is False or
                catalog_ids[key].get("TrimGroup") is True and catalog_ids[key].get("ParameterTypes")==["System.Char[]"]):
            classification = "unsupported_operation"
        if key is not None:
            oracle_exact[pos].add(key)
            if valid_op:
                oracle_known_coordinates.add(pos[:3])
            else:
                oracle_unknown_coordinates.add(pos[:3])
        else:
            unverified_positions.add(pos)
            oracle_unknown_coordinates.add(pos[:3])
        # Preserve unverified target ID so distinct unknown targets are not
        # collapsed merely because they shared an operation and position.
        oracle_classes[classification].add((pos, key if key is not None else target))
        if classification == "supported_exact_target":
            expected.add((pos, key))
        if detailed is not None:
            detailed.append((pos, target, key, classification, info))

    validate_coanchor_proof(usage, targets)
    emitted = set()
    nonpublic_indexer_arities = {(r["MetadataOwner"],r["MetadataName"],len(r["ParameterTypes"]))
                                for r in catalog_ids.values() if r.get("GetterIsPublic") is False}
    raw_usage = rows(usage, "Positions")
    for row in raw_usage:
        pos, target = position(row, len(target_ids))
        require(pos[0] in source_files, "Python usage outside compiler source inventory")
        key = target_ids[target]
        require(valid_operation(catalog_ids[key], pos[3]), "Unsupported Python emitted operation")
        require(not (catalog_ids[key].get("TrimGroup") is True and catalog_ids[key].get("ParameterTypes")==["System.Char[]"]),
                "Python emitted unsupported String.Trim vector competitor")
        require(not constructor_row(catalog_ids[key]) or
                catalog_ids[key]["NominalParameters"]==[p['Index'] for p in catalog_ids[key].get('ConstructorEnumParameters',())],
                "Python constructor emission uses unsupported nominal parameter")
        if catalog_ids[key].get("Indexer") is True:
            indexed=catalog_ids[key]
            require((indexed["MetadataOwner"],indexed["MetadataName"],len(indexed["ParameterTypes"]))
                    not in nonpublic_indexer_arities, "Python emitted an indexer with a same-arity non-public competitor")
            if indexed.get("GenericIndexer") is True:
                # A VAR formal may be a scalar only after closed receiver
                # substitution, proven by the bounded producer; retain the
                # original definition identity and compare exact emitted edge.
                require(all(slot is not None or value in INDEXER_SCALAR_PROOF
                            for value,slot in zip(indexed["ParameterTypes"],indexed["OwnerParameterSlots"])),
                        "Python generic indexer emission uses unsupported fixed key")
            else:
                require(indexed["MetadataName"] == "Item" and not indexed["NominalParameters"] and
                        all(value in INDEXER_SCALAR_PROOF for value in indexed["ParameterTypes"]),
                        "Python indexer emission uses unsupported nominal or non-proof key")
        require(pos[3] not in ("Write","ReadWrite") or catalog_ids[key].get("SetterIsPublic") is True,
                "Python property write lacks public setter proof")
        edge = (pos, key)
        require(edge not in emitted, "Duplicate Python emitted position-target edge")
        emitted.add(edge)

    matched = emitted & expected
    missing = expected - emitted
    wrong, unverified = set(), set()
    for pos, key in emitted - matched:
        # An unattributed exact-position oracle row may be the same target.
        # Treat it as unverified rather than inventing an incorrect binding.
        if (pos in unverified_positions or
                (pos not in oracle_exact and (pos[:3] not in oracle_known_coordinates or
                                             pos[:3] in oracle_unknown_coordinates))):
            unverified.add((pos, key))
        else:
            wrong.add((pos, key))
    if detail_hook is not None:
        # Preserve every raw Roslyn position-target row, including distinct
        # constructed target ordinals for the same normalized exact identity.
        # The callback sees the identical classification and join used above;
        # it must not recompute a broader/narrower coverage denominator.
        for pos, target, key, classification, info in detailed:
            if classification == "supported_exact_target":
                cause = "matched" if (pos, key) in matched else "supported_missing"
            else:
                cause = classification
            reason = unresolved_names.get((info["MetadataOwner"], info["MetadataName"]))
            detail_hook("oracle", pos, target, key, info, cause, reason)
        target_index = {key: i for i, key in enumerate(target_ids)}
        for cause, edges in (("wrong_python_emission", wrong), ("unverified_python_emission", unverified)):
            for pos, key in sorted(edges):
                detail_hook("python_only", pos, target_index[key], key, catalog_ids[key], cause, None)
    def examples(edges):
        return [describe(pos, key) for pos, key in sorted(edges)[:limit or None]]
    return {
        "scope": "Independent catalog-supported external declaration identities and explicit operations only; not full external FindUsage recall.",
        "source_commit": oracle["SourceCommit"], "source_fingerprint": oracle["SourceFingerprint"],
        "project": oracle["Project"], "compilation_fingerprint": oracle["CompilationFingerprint"],
        "roslyn_manifest_sha256": oracle["RoslynManifestSha256"],
        "python_evidence_sha256": usage["EvidenceSha256"],
        "compiler_preprocessor_symbols_verified": True, "compiler_reference_inputs_verified": True,
        "compiler_source_inventory_verified": True,
        "compiler_reference_count": sum(oracle_physical.values()),
        "catalog_target_count": len(catalog_ids), "catalog_unresolved_group_count": len(unresolved_names),
        "catalog_identity_conflicts": len(oracle_classes.get("catalog_identity_not_matched", ())),
        "oracle_raw_position_targets": len(raw_oracle),
        "oracle_position_targets_by_class": {k: len(v) for k, v in sorted(oracle_classes.items())},
        "supported_exact_expected": len(expected),
        "emitted": len(emitted), "matched": len(matched), "wrong": len(wrong), "unverified": len(unverified),
        "missing_supported": len(missing),
        "verified_precision": len(matched) / len(emitted) if emitted else None,
        "supported_recall": len(matched) / len(expected) if expected else None,
        "unsupported_or_unverified_oracle_position_targets": sum(len(v) for k, v in oracle_classes.items() if k != "supported_exact_target"),
        "examples": {"wrong": examples(wrong), "unverified": examples(unverified), "missing_supported": examples(missing)},
    }


def read(path):
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("usage", type=Path)
    parser.add_argument("--roslyn-manifest", type=Path, help="Roslyn semantic index.json; defaults to adjacent oracle directory")
    parser.add_argument("--limit", type=int, default=20, help="Example cap per status; zero keeps all")
    parser.add_argument("--require-complete-supported", action="store_true", help="Fail on any missing catalog-supported exact edge")
    args = parser.parse_args()
    try:
        oracle, oracle_sha = read(args.oracle)
        usage, usage_sha = read(args.usage)
        manifest, manifest_sha = read(args.roslyn_manifest or args.oracle.parent / "index.json")
        result = compare(oracle, usage, manifest, manifest_sha256=manifest_sha, limit=args.limit)
        result.update(oracle_sha256=oracle_sha, usage_sha256=usage_sha)
        print(json.dumps(result, ensure_ascii=True, indent=2, sort_keys=True))
        return int(bool(result["wrong"] or result["unverified"] or result["catalog_identity_conflicts"] or
                        (args.require_complete_supported and result["missing_supported"])))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"External member usage comparison failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
