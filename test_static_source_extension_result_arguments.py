import json
from pathlib import Path
import runpy
import tempfile
import unittest


class StaticSourceExtensionResultTests(unittest.TestCase):
    def test_exact_scoped_results_required(self):
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/binding/source_static_string_vector_result_arguments.cs.fixture'
        run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        source = fixture.read_text(encoding='utf-8')
        # Isolate the nominal pair for guards; its producers still have
        # individually known source calls when the outer proof is rejected.
        begin, end = source.index('        void Rows('), source.index('        void Run(')
        source = source[:begin] + source[end:]
        metadata = json.loads(fixture.with_name('source_static_string_vector_result_arguments.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            info = case.with_name('guard.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(run_case(case), 1)
            for bad in (
                source.replace('public static byte[] Bytes', 'public static object Bytes'),
                source.replace('public static string Text', 'public static object Text'),
                source.replace('Store.Put(e.Text(ValueKey), e.Bytes("Image"))',
                               'Store.Put(key: e.Text(ValueKey), data: e.Bytes("Image"))'),
            ):
                case.write_text(bad.replace('// call:vector,text,bytes', '// call:text,bytes'), encoding='utf-8')
                self.assertEqual(run_case(case), 1)
            # A visible assembly extension with the same name is not proof
            # that the exact source result was selected.
            obj = metadata['System.Object']
            obj[22].append('Bytes')
            obj[26]['Bytes'] = ['E']
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source.replace('// call:vector,text,bytes', '// call:text,bytes'), encoding='utf-8')
            self.assertEqual(run_case(case), 1)


if __name__ == '__main__':
    unittest.main()
