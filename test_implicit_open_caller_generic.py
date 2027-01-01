import json
from pathlib import Path
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
run_case = runpy.run_path(str(ROOT / 'tools/test-binding-cases.py'))['run_case']

class ImplicitOpenCallerGenericTests(unittest.TestCase):
    def test_unknown_competitors_constraints_and_capture_abstain(self):
        self.assertEqual(run_case(ROOT / 'tests/python-binding/implicit_open_caller_generic_guards.cs.fixture'), 4)
    def test_missing_external_class_conversion_evidence_abstains(self):
        fixture = ROOT / 'tests/binding/implicit_open_caller_generic.cs.fixture'
        data = json.loads(fixture.with_name('implicit_open_caller_generic.json').read_text())
        data['System.Linq.Expressions.Expression`1'] = data['System.Linq.Expressions.Expression`1'][:14]
        source = fixture.read_text().replace('// call:root', '// skip').replace('// call:source', '// read:data').replace('Derived Data { get; }','Derived Data { get; } // target:data')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'missing.cs.fixture'
            path.write_text(source)
            path.with_name('missing.json').write_text(json.dumps(data))
            self.assertEqual(run_case(path), 3)

if __name__ == '__main__':
    unittest.main()
