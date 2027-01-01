import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest


class RuntimeStringLengthPrivateFloatRangeTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/binding/runtime_string_length_private_float_range.cs.fixture'
        self.source = fixture.read_text(encoding='utf-8')
        self.metadata = json.loads(fixture.with_name('runtime_string_length_private_float_range.json').read_text(encoding='utf-8'))
        self.run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']

    def check(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'range.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('range.json').write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(self.run_case(case), 2)

    def test_exact_runtime_string_length(self):
        self.check(self.source, self.metadata)
        guarded = self.source.replace('// call:substring', '// skip')
        invalid = copy.deepcopy(self.metadata)
        invalid['System.String'][4].pop('Length')
        self.check(guarded, invalid)
        self.check(guarded.replace('data.Length - 1', 'data.Length - 1L'), self.metadata)

    def test_private_float_range_receiver_and_scope(self):
        guarded = self.source.replace('// call:range', '// skip')
        for source in (
            guarded.replace('float light)', 'double light)'),
            guarded.replace('.Limit(0, 255)', '.Limit(low: 0, high: 255)'),
            guarded.replace('private static float Limit', 'private static double Limit').replace('this float x', 'this double x'),
            guarded.replace('private static float Limit', '} static class Other { private static float Limit'),
        ):
            self.check(source, self.metadata)
        invalid = copy.deepcopy(self.metadata)
        invalid['System.Single'][2].append('Limit')
        self.check(guarded, invalid)
        invalid = copy.deepcopy(self.metadata)
        invalid['System.Object'][22].append('Limit')
        invalid['System.Object'][26]['Limit'] = ['N']
        self.check(guarded, invalid)


if __name__ == '__main__':
    unittest.main()
