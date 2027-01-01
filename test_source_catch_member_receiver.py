import json
from pathlib import Path
import runpy
import tempfile
import unittest


class SourceCatchMemberTests(unittest.TestCase):
    def test_exact_exception_path_and_catch_body_only(self):
        root=Path(__file__).resolve().parent
        fixture=root/'tests/binding/source_catch_member_receiver.cs.fixture'
        source=fixture.read_text()
        metadata=json.loads(fixture.with_name('source_catch_member_receiver.json').read_text())
        run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)/'guard.cs.fixture'
            info=case.with_name('guard.json')
            info.write_text(json.dumps(metadata))
            case.write_text(source)
            self.assertEqual(run_case(case),3)
            # A different catch declaration with no proven Exception base
            # must not resolve a similarly spelled source member.
            bad=source.replace('class NetworkFailure : Exception','class NetworkFailure')
            case.write_text(bad.replace('// read:empty','// skip').replace('// write:empty','// skip'))
            self.assertEqual(run_case(case),3)
            # The new body proof deliberately does not extend to filters.
            case.write_text(source.replace('catch (HttpFailure ex) {',
                'catch (HttpFailure ex) when (ex.EmptyMessageBody) /* filter */ { // skip'))
            self.assertEqual(run_case(case),4)
            # Static declarations are not instance values; normal access
            # checks remain in force in the newly typed catch receiver.
            bad=source.replace('internal bool EmptyMessageBody { get; set; } // target:empty',
                               'internal static bool EmptyMessageBody { get; set; } // target:empty')
            case.write_text(bad.replace('// read:empty','// skip').replace('// write:empty','// skip'))
            self.assertEqual(run_case(case),3)
            # Missing external Exception identity blocks both catch receivers.
            metadata.pop('System.Exception')
            info.write_text(json.dumps(metadata))
            case.write_text(source.replace('// read:empty','// skip').replace('// write:empty','// skip').replace('// read:other','// skip'))
            self.assertEqual(run_case(case),3)


if __name__=='__main__':
    unittest.main()
