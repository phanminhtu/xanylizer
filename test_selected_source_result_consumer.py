import json
from pathlib import Path
import runpy
import tempfile
import unittest


class SelectedSourceResultTests(unittest.TestCase):
    def test_requires_selected_producer_and_exact_consumer(self):
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/binding/selected_source_result_consumer.cs.fixture'
        source = fixture.read_text(encoding='utf-8')
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        metadata = json.loads(fixture.with_name('selected_source_result_consumer.json').read_text(encoding='utf-8'))
        # A small direct call is enough to isolate each refusal.
        begin, end = source.index('            var mapper'), source.index('        }\n    }\n}')
        source = source[:begin] + source[end:]
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            info = case.with_name('guard.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(run_case(case), 1)
            for bad in (
                source.replace(' where T : class', ''),
                source.replace('public void Apply(Stream input, object model) {} // target:apply',
                               'private void Apply(Stream input, object model) {} // target:apply'),
                source.replace('public void Apply(Stream input, object model) {} // target:apply',
                               'public void Apply(Stream input, object model) {} // target:apply\n'
                               '        public void Apply(Stream input, string model) {}'),
                source.replace('public void Apply(Stream input, object model) {} // target:apply',
                               'public void Apply(Stream input, Action model) {} // target:apply'),
            ):
                case.write_text(bad.replace('// call:build,apply', '// call:build'), encoding='utf-8')
                self.assertEqual(run_case(case), 1)
            # No source-bound producer: a dynamic receiver cannot authorize
            # the guessed nominal result even if declarations share the name.
            bad = source.replace('Producer source, MemoryStream', 'dynamic source, MemoryStream')
            case.write_text(bad.replace('// call:build,apply', '// skip'), encoding='utf-8')
            self.assertEqual(run_case(case), 1)

    def test_object_result_requires_complete_extension_inventory(self):
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/binding/selected_source_result_consumer.cs.fixture'
        source = fixture.read_text(encoding='utf-8')
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        metadata = json.loads(fixture.with_name('selected_source_result_consumer.json').read_text(encoding='utf-8'))
        begin, end = source.index('            source.Build(reader)'), source.index('            T captured')
        source = source[:begin] + '            source.Read(key:"A").Number(); // call:read,number\n' + source[end:]
        begin, end = source.index('            T captured'), source.index('        }\n    }\n}')
        source = source[:begin] + source[end:]
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            info = case.with_name('guard.json')
            case.write_text(source, encoding='utf-8')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(run_case(case), 1)
            case.write_text(source.replace('public object Read', 'public dynamic Read').replace(
                '// call:read,number','// call:read'), encoding='utf-8')
            self.assertEqual(run_case(case), 1)
            case.write_text(source.replace('// call:read,number','// call:read'), encoding='utf-8')
            metadata['System.Object'][22] = ['Number']
            info.write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(run_case(case), 1)
            metadata['System.Object'] = metadata['System.Object'][:4]
            info.write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(run_case(case), 1)


if __name__ == '__main__':
    unittest.main()
