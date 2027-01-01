"""Report all external oracle position-target rows, with verified coverage or inventory only.

The verified mode uses the exact comparison engine for validation/classification.
Inventory-only mode never declares a Python match/miss or compiler-input parity.
No source text is read/published. Outputs are new local CSV/JSON files.
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
import runpy
import sys

COMPARE = runpy.run_path(str(Path(__file__).with_name("compare-external-member-usage.py")))
compare = COMPARE["compare"]
require = COMPARE["require"]
rows = COMPARE["rows"]
string = COMPARE["string"]
identity = COMPARE["identity"]
position = COMPARE["position"]
reference_key = COMPARE["reference_key"]
valid_operation = COMPARE["valid_operation"]
read = COMPARE["read"]


GROUP_FIELDS = ("origin", "metadata_owner", "metadata_name", "kind", "reference_sha256",
                "module_mvid", "metadata_token", "assembly_identity", "documentation_id",
                "operation", "cause", "catalog_reason", "attribution", "forwarded_via",
                "unverified_target_id")
POSITION_FIELDS = GROUP_FIELDS + ("file", "line", "column", "target_id", "unique_semantic_edge")
SUMMARY_FIELDS = GROUP_FIELDS + ("raw_position_targets", "unique_semantic_edges", "file_count",
                                  "example_file", "example_line", "example_column")


def detail_record(origin, pos, target, key, info, cause, reason):
    file, line, column, operation = pos
    exact = key is not None
    digest, module, token, kind, owner = key if exact else (
        "", info.get("ModuleMvid") or "", info.get("MetadataToken"), info.get("Kind"), info.get("MetadataOwner"))
    # Unknown attribution retains observed metadata but no fabricated SHA
    # or merged identity. Distinct unknown target ordinals remain distinct.
    forwarders = info.get("ForwardedVia", [])
    require(isinstance(forwarders, list) and all(isinstance(value, str) for value in forwarders),
            "Invalid forwarded origin list")
    return {
        "origin": origin, "metadata_owner": owner, "metadata_name": info["MetadataName"], "kind": kind,
        "reference_sha256": digest, "module_mvid": module, "metadata_token": token,
        "assembly_identity": info.get("AssemblyIdentity"), "documentation_id": info.get("DocumentationId"),
        "operation": operation, "cause": cause, "catalog_reason": reason,
        "attribution": info["Attribution"], "forwarded_via": json.dumps(forwarders, ensure_ascii=True),
        "unverified_target_id": None if exact else target,
        "file": file, "line": line, "column": column, "target_id": target,
    }


def inventory(oracle, hook):
    """Validate internal structural identities, but do not claim coverage parity."""
    require(isinstance(oracle, dict) and oracle.get("Schema") == 1, "Unsupported oracle schema")
    for field in ("SourceCommit", "Project", "SourceFingerprint", "CompilationFingerprint", "RoslynManifestSha256"):
        string(oracle, field)
    require(COMPARE["COMMIT"].fullmatch(oracle["SourceCommit"]), "Invalid SourceCommit")
    for field in ("SourceFingerprint", "CompilationFingerprint", "RoslynManifestSha256", "CompilerInputKey"):
        COMPARE["sha"](oracle.get(field), field)
    refs = set()
    for row in rows(oracle, "ReferenceInputs"):
        if row.get("Status") == "observed_reference_file":
            ref = row.get("File")
            require(isinstance(ref, dict), "Observed reference lacks physical file")
            refs.add(reference_key({**row, "ModuleMvid":ref.get("ModuleMvid")}, ref, oracle=True))
    targets = rows(oracle, "Targets")
    identities = []
    for info in targets:
        for field in ("MetadataOwner", "MetadataName", "Kind", "Attribution"):
            string(info, field)
        if info["Attribution"] in COMPARE["EXACT_ORACLE"]:
            key, ref = identity(info, oracle=True)
            require(ref in refs, "Exact oracle target lacks reference evidence")
        else:
            key = None
        identities.append(key)
    raw = rows(oracle, "Positions")
    for row in raw:
        pos, target = position(row, len(targets))
        info, key = targets[target], identities[target]
        if not valid_operation(info, pos[3], oracle=True):
            cause = "unsupported_operation"
        elif key is None:
            cause = "oracle_attribution_unverified"
        else:
            cause = "oracle_exact_inventory_only"
        hook("oracle", pos, target, key, info, cause, None)
    return {"scope":"Oracle inventory only; no Python coverage or compiler-input parity validated.",
            "source_commit":oracle["SourceCommit"], "source_fingerprint":oracle["SourceFingerprint"],
            "compilation_fingerprint":oracle["CompilationFingerprint"], "project":oracle["Project"],
            "roslyn_manifest_sha256":oracle["RoslynManifestSha256"],
            "oracle_raw_position_targets":len(raw),
            "catalog_target_count":None, "supported_exact_expected":None, "emitted":None,
            "matched":None, "wrong":None, "unverified":None, "missing_supported":None,
            "verified_precision":None, "supported_recall":None}


def report(oracle, usage=None, manifest=None, *, manifest_sha256=None):
    details = []
    seen = set()
    def hook(origin, pos, target, key, info, cause, reason):
        value = detail_record(origin, pos, target, key, info, cause, reason)
        # Semantic uniqueness follows the comparison engine's normalized
        # position/identity key, not Roslyn target ordinal or display name.
        unique = (origin, pos, key if key is not None else ("unverified", target), cause)
        value["unique_semantic_edge"] = unique not in seen
        seen.add(unique)
        details.append(value)
    if usage is None:
        require(manifest is None and manifest_sha256 is None, "Inventory mode does not establish manifest parity")
        summary = inventory(oracle, hook)
        mode = "oracle_inventory_only"
    else:
        summary = compare(oracle, usage, manifest, manifest_sha256=manifest_sha256, detail_hook=hook)
        mode = "verified_bounded_comparison"

    groups = {}
    file_sets = defaultdict(set)
    raw_causes, unique_causes = Counter(), Counter()
    raw_reasons, unique_reasons = Counter(), Counter()
    for item in details:
        key = tuple(item[name] for name in GROUP_FIELDS)
        val = groups.get(key)
        if val is None:
            val = groups[key] = {field:item[field] for field in GROUP_FIELDS}
            val.update(raw_position_targets=0, unique_semantic_edges=0, file_count=0,
                       example_file=item["file"], example_line=item["line"], example_column=item["column"])
        val["raw_position_targets"] += 1
        val["unique_semantic_edges"] += int(item["unique_semantic_edge"])
        file_sets[key].add(item["file"])
        origin_cause = (item["origin"], item["cause"])
        raw_causes[origin_cause] += 1
        unique_causes[origin_cause] += int(item["unique_semantic_edge"])
        if item["origin"] == "oracle" and item["catalog_reason"] and item["cause"] == "catalog_group_unresolved":
            raw_reasons[item["catalog_reason"]] += 1
            unique_reasons[item["catalog_reason"]] += int(item["unique_semantic_edge"])
    for key,val in groups.items():
        val["file_count"] = len(file_sets[key])
    grouped = sorted(groups.values(), key=lambda r: (-r["unique_semantic_edges"], -r["raw_position_targets"],
                  tuple("" if r[k] is None else str(r[k]) for k in GROUP_FIELDS)))
    # Sorting rows does not change the first-seen duplicate flag. The raw
    # target ID preserves all original target ordinals and exact coordinates.
    details.sort(key=lambda r:(r["origin"],r["file"],r["line"],r["column"],r["operation"],r["target_id"]))
    require(sum(v for (o,_),v in raw_causes.items() if o=="oracle") == summary["oracle_raw_position_targets"],
            "Lost raw oracle rows")
    if usage is not None:
        for cause, field, origin in (("matched","matched","oracle"),("supported_missing","missing_supported","oracle"),
                                     ("wrong_python_emission","wrong","python_only"),("unverified_python_emission","unverified","python_only")):
            require(unique_causes[origin,cause] == summary[field], "Coverage count disagrees with exact comparison")
    def top(values):
        return [{"metadata_owner":r["metadata_owner"],"metadata_name":r["metadata_name"],
                 "reference_sha256":r["reference_sha256"],"module_mvid":r["module_mvid"],
                 "metadata_token":r["metadata_token"],"operation":r["operation"],"cause":r["cause"],
                 "catalog_reason":r["catalog_reason"],"raw_position_targets":r["raw_position_targets"],
                 "unique_semantic_edges":r["unique_semantic_edges"]} for r in values[:20]]
    result = {
        "format":"ExternalCoverageReport/v1", "mode":mode,
        "coverage_verified":usage is not None,
        "comparison":summary,
        "counts_by_origin_and_cause":[{"origin":o,"cause":c,"raw_position_targets":raw_causes[o,c],
                                       "unique_semantic_edges":unique_causes[o,c]}
                                      for o,c in sorted(raw_causes)],
        "group_count":len(grouped), "position_row_count":len(details),
        "catalog_unresolved_reasons":[{"reason":reason,"raw_position_targets":raw_reasons[reason],
                                       "unique_semantic_edges":unique_reasons[reason]} for reason in sorted(raw_reasons)],
        "top_groups":top(grouped),
        "top_supported_missing_groups":top([r for r in grouped if r["cause"]=="supported_missing"]),
        "top_catalog_unresolved_groups":top([r for r in grouped if r["cause"]=="catalog_group_unresolved"]),
        "denominator_note":"Raw rows include all oracle target ordinals; unique semantic edges normalize exact binary identity plus position and operation. Only matched + supported_missing are bounded recall denominator. Python-only errors are not oracle rows. Inventory-only mode has no recall/precision denominator.",
    }
    return result, grouped, details


def write_csv(path, fields, values):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(values)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("--usage", type=Path, help="Independent Python usage sidecar")
    parser.add_argument("--roslyn-manifest", type=Path, help="Exact Roslyn index.json; defaults adjacent")
    parser.add_argument("--inventory-only", action="store_true", help="Export only observed oracle inventory; no coverage claim")
    parser.add_argument("--output", required=True, type=Path, help="New output directory")
    args=parser.parse_args()
    try:
        require(args.inventory_only != bool(args.usage), "Choose exactly one of --usage or --inventory-only")
        oracle, oracle_sha=read(args.oracle)
        usage=manifest=usage_sha=manifest_sha=None
        if args.usage:
            usage,usage_sha=read(args.usage)
            manifest,manifest_sha=read(args.roslyn_manifest or args.oracle.parent/"index.json")
        else:
            require(args.roslyn_manifest is None, "Manifest only belongs to verified coverage mode")
        result,groups,positions=report(oracle,usage,manifest,manifest_sha256=manifest_sha)
        result["oracle_sha256"]=oracle_sha
        result["usage_sha256"]=usage_sha
        args.output.mkdir(parents=True,exist_ok=False)
        (args.output/"summary.json").write_text(json.dumps(result,ensure_ascii=True,indent=2)+"\n",encoding="utf8")
        (args.output/"groups.json").write_text(json.dumps(groups,ensure_ascii=True,separators=(",",":"))+"\n",encoding="utf8")
        write_csv(args.output/"groups.csv",SUMMARY_FIELDS,groups)
        write_csv(args.output/"positions.csv",POSITION_FIELDS,positions)
        print(json.dumps(result,ensure_ascii=True))
        summary=result["comparison"]
        return int(bool(summary.get("wrong") or summary.get("unverified") or summary.get("catalog_identity_conflicts")))
    except (OSError,ValueError,KeyError,TypeError) as error:
        print("External coverage report failed: "+str(error),file=sys.stderr)
        return 1
if __name__=="__main__":
    raise SystemExit(main())
