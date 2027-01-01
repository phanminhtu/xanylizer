from pathlib import Path
import runpy
import tempfile
import unittest


class StaticArrayCaptureTests(unittest.TestCase):
    def test_exact_static_array_and_direct_distinct_parameter(self):
        root=Path(__file__).resolve().parent
        source=(root/'tests/binding/static_array_capture_index_selector.cs.fixture').read_text()
        run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)/'guard.cs.fixture'
            case.write_text(source)
            self.assertEqual(run_case(case),2)
            for bad in (
                source.replace('index => Statuses[index]', 'Statuses => Statuses[Statuses]'),
                source.replace('index => Statuses[index]', 'index => Statuses[0]'),
                source.replace('index => Statuses[index]', 'index => (Statuses[index] + "")'),
                source.replace('private static readonly string[] Statuses','private static readonly List<string> Statuses')
                      .replace('{ "ok", "fail" }','new List<string>()'),
            ):
                case.write_text(bad.replace('StringComparer.Ordinal); // read:statuses',
                                            'StringComparer.Ordinal); // skip'))
                self.assertEqual(run_case(case),2)
            bad=source.replace('private static readonly string[] Statuses','private readonly string[] Statuses')
            case.write_text(bad.replace('// read:statuses','// skip'))
            self.assertEqual(run_case(case),2)


if __name__=='__main__':
    unittest.main()
