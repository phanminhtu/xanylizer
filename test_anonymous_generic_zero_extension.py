import json
from pathlib import Path
import runpy
import tempfile
import unittest


class AnonymousGenericZeroTests(unittest.TestCase):
    def test_exact_anonymous_receiver_and_unique_scope(self):
        root=Path(__file__).resolve().parent
        fixture=root/'tests/binding/anonymous_generic_zero_extension.cs.fixture'
        source=fixture.read_text()
        metadata=json.loads(fixture.with_name('anonymous_generic_zero_extension.json').read_text())
        run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)/'guard.cs.fixture'
            info=case.with_name('guard.json')
            info.write_text(json.dumps(metadata))
            case.write_text(source)
            self.assertEqual(run_case(case),2)
            for bad in (
                source.replace('this T value) =>','this T value) where T : class =>'),
                source.replace('public static string Encode<T>(this T value) => ""; // target:encode',
                               'public static string Encode<T>(this T value) => ""; // target:encode\n'
                               '        public static string Encode(this object value) => "";'),
                source.replace('var request = new { username = user, password = pass };',
                               'var request = new { Encode = new System.Func<string>(() => "") };')
                      .replace('// call:encode\n        }','// skip\n        }',1),
            ):
                # The property-only guard retains the separate direct call.
                expected=bad if '// skip' in bad else bad.replace('// call:encode','// skip')
                case.write_text(expected)
                self.assertEqual(run_case(case),2)
            case.write_text(source.replace('// call:encode','// skip'))
            metadata['System.Object'][22]=['Encode']
            info.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case),2)
            info.write_text('{}')
            self.assertEqual(run_case(case),2)


if __name__=='__main__':
    unittest.main()
