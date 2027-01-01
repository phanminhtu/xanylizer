import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest


class ForeachSameNameLocalStaticConcatTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/binding/foreach_same_name_local_static_string_concat.cs.fixture'
        self.source = fixture.read_text(encoding='utf-8')
        self.metadata = json.loads(fixture.with_name('foreach_same_name_local_static_string_concat.json').read_text(encoding='utf-8'))
        self.run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']

    def check(self, source, metadata=None):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'same.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('same.json').write_text(json.dumps(metadata if metadata is not None else self.metadata), encoding='utf-8')
            self.assertEqual(self.run_case(case), 2)

    def test_exact_local_type_and_two_string_operands(self):
        self.check(self.source)
        self.check(self.source.replace("ReadPaths(string path = null)", "ReadPaths(string path)"))
        # The route must not intercept an otherwise valid instance call.
        self.check(self.source.replace('public static List<string> ReadPaths', 'public List<string> ReadPaths'))
        guarded = self.source.replace('// call:path', '// read:attachment,filename')
        for source in (
            guarded.replace('Loader Loader = new Loader()', 'var Loader = new Loader()'),
            guarded.replace('Loader Loader = new Loader()', 'Loader Loader = null'),
            guarded.replace('Loader Loader = new Loader()', 'Loader loader = new Loader()').replace('Loader.ReadPaths', 'loader.ReadPaths'),
            guarded.replace('public string FileName', 'public object FileName'),
            guarded.replace('public static string Attachment', 'public static object Attachment'),
            guarded.replace('Loader.ReadPaths(Settings', 'Loader.ReadPaths(path: Settings'),
            guarded.replace('public static List<string> ReadPaths(string path = null)', 'public static List<string> ReadPaths(object path = null)'),
            guarded.replace('public class Loader {', 'public class Loader { public static List<string> ReadPaths(int value) => null;'),
        ):
            self.check(source)
        missing = copy.deepcopy(self.metadata)
        missing.pop('System.Collections.Generic.IList' + chr(96) + '1')
        self.check(guarded.replace('// read:attachment,filename', '// read:attachment'), missing)


if __name__ == '__main__':
    unittest.main()
