"""Lossless grouped external coverage; exact comparator remains the authority."""
import copy
import csv
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

from test_compare_external_member_usage import fixture

ROOT=Path(__file__).parent
MODULE=runpy.run_path(str(ROOT/"tools/report-external-coverage.py"))
report=MODULE["report"]


def manifest(oracle):
    value={key:oracle[key] for key in ("Project","SourceCommit","SourceFingerprint","CompilationFingerprint")}
    value.update(Format=2,Engine="Roslyn",AnalysisLevel="Semantic",IsDirty=False,
                 CSharpOptions={"UnmappedTrees":0,"PreprocessorSymbols":["DEBUG"],"Sources":[{"Path":"Case.cs"}]})
    return value


class CoverageReportTests(unittest.TestCase):
    def test_verified_groups_preserve_all_raw_rows_and_exact_denominator(self):
        oracle,usage,pos=fixture()
        usage["Positions"] += [pos(2,0),pos(4,0)]
        usage["Catalog"]["Unresolved"][0]["Reason"]="forwarded_owner"
        summary,groups,detail=report(oracle,usage,manifest(oracle),manifest_sha256="d"*64)
        self.assertEqual(summary["mode"],"verified_bounded_comparison")
        self.assertTrue(summary["coverage_verified"])
        self.assertEqual(len([r for r in detail if r["origin"]=="oracle"]),len(oracle["Positions"]))
        self.assertEqual(len(detail),10)
        self.assertEqual(summary["comparison"]["matched"],2)
        self.assertEqual(summary["comparison"]["missing_supported"],2)
        self.assertEqual(summary["comparison"]["wrong"],1)
        self.assertEqual(summary["comparison"]["unverified"],1)
        duplicate=[r for r in detail if r["origin"]=="oracle" and r["line"]==3]
        self.assertEqual(len(duplicate),2)
        self.assertEqual(sum(r["unique_semantic_edge"] for r in duplicate),1)
        self.assertEqual({r["cause"] for r in duplicate},{"matched"})
        self.assertEqual([r for r in detail if r["line"]==5][0]["catalog_reason"],"forwarded_owner")
        unknown=[r for r in detail if r["cause"]=="oracle_attribution_unverified"][0]
        self.assertEqual(unknown["reference_sha256"],"")
        self.assertIsNotNone(unknown["unverified_target_id"])
        self.assertEqual(sum(r["raw_position_targets"] for r in groups),len(detail))
        self.assertEqual(sum(r["unique_semantic_edges"] for r in groups),len(detail)-1)

    def test_inventory_is_not_missing_or_precision(self):
        oracle,usage,pos=fixture()
        summary,groups,detail=report(oracle)
        self.assertFalse(summary["coverage_verified"])
        for key in ("matched","missing_supported","supported_recall","verified_precision","supported_exact_expected"):
            self.assertIsNone(summary["comparison"][key])
        self.assertEqual(len(detail),len(oracle["Positions"]))
        self.assertFalse({"matched","supported_missing"} & {r["cause"] for r in detail})
        self.assertEqual({r["cause"] for r in detail},{"oracle_exact_inventory_only","unsupported_operation","oracle_attribution_unverified"})

    def test_bad_evidence_cannot_publish_report(self):
        oracle,usage,pos=fixture()
        bad=copy.deepcopy(usage);bad["SourceFingerprint"]="0"*64
        with self.assertRaises(ValueError):report(oracle,bad,manifest(oracle),manifest_sha256="d"*64)
        bad=copy.deepcopy(oracle);bad["Targets"][0]["DefiningReference"]=dict(bad["Targets"][0]["DefiningReference"],Sha256="5"*64)
        with self.assertRaises(ValueError):report(bad)

    def test_cli_outputs_csv_json_without_overwrite(self):
        oracle,_,_=fixture()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            p=root/"oracle.json";p.write_text(json.dumps(oracle),encoding="utf8")
            out=root/"report"
            command=[sys.executable,str(ROOT/"tools/report-external-coverage.py"),str(p),"--inventory-only","--output",str(out)]
            result=subprocess.run(command,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(sorted(p.name for p in out.iterdir()),["groups.csv","groups.json","positions.csv","summary.json"])
            with (out/"positions.csv").open(encoding="utf-8-sig",newline="") as stream:
                self.assertEqual(len(list(csv.DictReader(stream))),len(oracle["Positions"]))
            self.assertNotEqual(subprocess.run(command,capture_output=True).returncode,0)


if __name__=="__main__":unittest.main()
