import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest

class NullableParameterValueOverloadTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        case = root/'tests/binding/nullable_parameter_value_overload.cs.fixture'
        self.source = case.read_text()
        self.metadata = json.loads(case.with_name('nullable_parameter_value_overload.json').read_text())
        self.run_case = runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']

    def check(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory)/'guard.cs.fixture'
            case.write_text(source)
            case.with_name('guard.json').write_text(json.dumps(metadata))
            return self.run_case(case)

    def test_exact_nullable_parameter_values(self):
        self.assertEqual(self.check(self.source, self.metadata), 2)
        field = self.source.replace("// Engine parameter declared below","Engine DDE;").replace("Load(Engine DDE, ", "Load(")
        self.assertEqual(self.check(field, self.metadata), 2)

    def test_no_getter_or_wrong_shape(self):
        source = self.source.replace('// call:date', '// skip')
        for mutation in ('missing_getter', 'wrong_slot', 'wrong_kind'):
            metadata = copy.deepcopy(self.metadata)
            if mutation == 'missing_getter': metadata['System.Nullable`1'][8].pop('Value')
            if mutation == 'wrong_slot': metadata['System.Nullable`1'][8]['Value'] = 1
            if mutation == 'wrong_kind': metadata['System.Nullable`1'][0] = 'class'
            self.check(source, metadata)
        for broken in (
            source.replace('from.Value, to.Value', 'from.Value, to.HasValue'),
            source.replace('from.Value, to.Value', 'from.Value, from.Value'),
            source.replace('DateTime? from = null', 'object from = null'),
        ):
            self.check(broken, self.metadata)
