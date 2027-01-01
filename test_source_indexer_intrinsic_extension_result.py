import json
from pathlib import Path
import runpy
import tempfile
import unittest


class SourceIndexerIntrinsicResultTests(unittest.TestCase):
    def test_exact_intrinsic_return_not_source_or_unknown_nominal(self):
        root=Path(__file__).resolve().parent
        fixture=root/'tests/binding/source_indexer_intrinsic_extension_result.cs.fixture'
        source=fixture.read_text()
        metadata=json.loads(fixture.with_name('source_indexer_intrinsic_extension_result.json').read_text())
        run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)/'guard.cs.fixture'
            info=case.with_name('guard.json')
            info.write_text(json.dumps(metadata))
            case.write_text(source)
            self.assertEqual(run_case(case),4)
            bad=source.replace('public static Int64 Unpack(this long id) => (Int64)(id >> 32)',
                               'public static Item Unpack(this long id) => new Item()')
            case.write_text(bad.replace('// read:longkey,tables','// read:tables'))
            self.assertEqual(run_case(case),4)
            # An incomplete intrinsic ValueType ancestry cannot justify
            # keyword normalization of the extension's nominal return.
            bad=source.replace('public Int64 Id','public long Id')
            bad=bad.replace('// read:longkey,tables','// read:tables').replace('// read:intkey,tables','// read:tables')
            case.write_text(bad)
            metadata.pop('System.ValueType')
            info.write_text(json.dumps(metadata))
            self.assertEqual(run_case(case),4)


if __name__=='__main__':
    unittest.main()
