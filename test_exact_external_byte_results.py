import copy
import json
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest

from csharp_assembly_cache import AssemblyMetadataCache, _decode
from csharp_assembly_types import ExtensionInventory


class ExactExternalByteResultsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parent
        self.run_case = runpy.run_path(str(self.root / 'tools/test-binding-cases.py'))['run_case']

    def fixture(self, name):
        path = self.root / 'tests/binding' / (name + '.cs.fixture')
        return path.read_text(encoding='utf-8'), json.loads(path.with_name(name + '.json').read_text(encoding='utf-8'))

    def test_encoding_vector_metadata_cache_roundtrip_and_guards(self):
        _, metadata = self.fixture('encoding_exact_byte_vector_result')
        self.assertEqual(metadata['System.Text.Encoding'][40], {'GetBytes': 'string_vector'})
        decoded, _ = _decode(json.dumps([metadata, None, None, None]), False)
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            key, selected = 'a' * 64, {'GetBytes'}
            inventory = ExtensionInventory()
            cache.put(key, selected, decoded, inventory)
            restored, restored_inventory = cache.get(key, selected)
            self.assertEqual(restored, decoded)
            self.assertEqual(restored_inventory, inventory)
            self.assertEqual(cache.hits, 1)
        for bad in ('incorrect', True, ['string_vector']):
            changed = copy.deepcopy(metadata)
            changed['System.Text.Encoding'][40]['GetBytes'] = bad
            with self.assertRaisesRegex(ValueError, 'metadata type row'):
                _decode(json.dumps([changed, None, None, None]), False)
        changed = copy.deepcopy(metadata)
        changed['Unrelated.Encoding'] = changed.pop('System.Text.Encoding')
        with self.assertRaisesRegex(ValueError, 'metadata type row'):
            _decode(json.dumps([changed, None, None, None]), False)

    def test_encoding_byte_argument_requires_exact_string_and_metadata(self):
        source, metadata = self.fixture('encoding_exact_byte_vector_result')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'encoding.cs.fixture'
            info = case.with_name('encoding.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(self.run_case(case), 2)
            guarded = source.replace('// call:vector', '// skip').replace('// call:text', '// skip')
            for bad in (
                guarded.replace('string input, Encoding encoding', 'char[] input, Encoding encoding'),
                guarded.replace('encoding.GetBytes(input)', 'encoding.GetBytes(s: input)'),
            ):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(self.run_case(case), 2)
            metadata['System.Text.Encoding'][40] = {}
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(guarded, encoding='utf-8')
            self.assertEqual(self.run_case(case), 2)

    def test_two_byte_producers_require_exact_visible_extension_group(self):
        source, metadata = self.fixture('external_byte_vector_pair_extension')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'pair.cs.fixture'
            info = case.with_name('pair.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)
            guarded = source.replace('// call:vector', '// skip')
            for bad in (
                guarded.replace('second.ToArray()', 'second'),
                guarded.replace('second.ToArray()', 'second.ToArray(1)'),
                guarded.replace('this byte[] first, byte[] second', 'this byte[] first, object second'),
                guarded.replace('first.ToArray().Match(second.ToArray())', 'first.ToArray().Match(second: second.ToArray())'),
            ):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(self.run_case(case), 1)
            metadata['System.Object'][22].append('Match')
            metadata['System.Object'][26]['Match'] = ['E']
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(guarded, encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)

    def test_using_body_parameter_is_not_a_guessed_byte_vector(self):
        source, metadata = self.fixture('using_body_byte_parameter_overload')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'resource.cs.fixture'
            info = case.with_name('resource.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)
            guarded = source.replace('// call:vector', '// skip')
            for bad in (
                guarded.replace('Run(byte[] data)', 'Run(object data)'),
                guarded.replace('return Format(data);', 'return Format(data: data);'),
            ):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(self.run_case(case), 1)

    def test_external_class_receiver_does_not_stop_outer_byte_extension_search(self):
        source, metadata = self.fixture('external_byte_vector_pair_extension')
        image = json.loads((self.root / 'tests/python-binding/inherited_image_getter_extension.json').read_text(encoding='utf-8'))
        metadata['System.Drawing.Image'] = image['System.Drawing.Image']
        source = source.replace('using E;', 'using E;\nusing System.Drawing;').replace(
            '    class Reader', '    static class Near { public static bool Match(this Image a, Image b) => false; }\n    class Reader')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'pair.cs.fixture'
            info = case.with_name('pair.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)
            guarded = source.replace('// call:vector', '// skip')
            for bad in (
                guarded.replace('this Image a, Image b', 'this object a, object b'),
                guarded.replace('this Image a, Image b', 'this Image a, Image b = null'),
            ):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(self.run_case(case), 1)
            case.write_text(guarded, encoding='utf-8')
            for proof in (None, True):
                changed = copy.deepcopy(metadata)
                changed['System.Drawing.Image'][14] = proof
                info.write_text(json.dumps(changed), encoding='utf-8')
                self.assertEqual(self.run_case(case), 1)

    def test_using_body_byte_parameter_extension_receiver(self):
        source, metadata = self.fixture('using_body_byte_parameter_overload')
        source = source.replace('Run(byte[] data)', 'Run(this byte[] data)')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'resource.cs.fixture'
            case.with_name('resource.json').write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)
            bad = source.replace('// call:vector', '// skip').replace('this byte[] data', 'ref byte[] data')
            case.write_text(bad, encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)


if __name__ == '__main__':
    unittest.main()
