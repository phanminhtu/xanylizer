import copy
import json
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest

from csharp_assembly_cache import AssemblyMetadataCache, _decode
from csharp_assembly_types import ExtensionInventory


class ExactImageAndSetterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parent
        self.run_case = runpy.run_path(str(self.root / 'tools/test-binding-cases.py'))['run_case']

    def fixture(self, name):
        path = self.root / 'tests/python-binding' / (name + '.cs.fixture')
        return path.read_text(encoding='utf-8'), json.loads(path.with_name(name + '.json').read_text(encoding='utf-8'))

    def test_image_stream_metadata_cache_roundtrip(self):
        _, metadata = self.fixture('using_static_image_result_overload')
        name = 'System.Drawing.Image'
        self.assertEqual(metadata[name][43], {'FromStream': 'stream_image'})
        decoded, _ = _decode(json.dumps([metadata, None, None, None]), False)
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            key, selected = 'a' * 64, {'FromStream'}
            inventory = ExtensionInventory()
            cache.put(key, selected, decoded, inventory)
            restored, origins = cache.get(key, selected)
            self.assertEqual(restored, decoded)
            self.assertEqual(origins, inventory)
            self.assertEqual(cache.hits, 1)
        for bad in (True, 'unknown', ['stream_image']):
            invalid = copy.deepcopy(metadata)
            invalid[name][43]['FromStream'] = bad
            with self.assertRaisesRegex(ValueError, 'metadata type row'):
                _decode(json.dumps([invalid, None, None, None]), False)
        invalid = copy.deepcopy(metadata)
        invalid['Other.Image'] = invalid.pop(name)
        with self.assertRaisesRegex(ValueError, 'metadata type row'):
            _decode(json.dumps([invalid, None, None, None]), False)

    def test_static_image_result_requires_exact_using_type_and_group(self):
        source, metadata = self.fixture('using_static_image_result_overload')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'image.cs.fixture'
            info = case.with_name('image.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)
            guarded = source.replace('// call:image', '// skip')
            for bad in (
                guarded.replace('Image.FromStream(stream)', 'Image.FromStream(stream, true)'),
                guarded.replace('Image.FromStream(stream)', 'Image.FromStream(stream: stream)'),
                guarded.replace('new MemoryStream(data)', 'new object()'),
                guarded.replace('Add(key, image)', 'Add(key: key, image: image)'),
            ):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(self.run_case(case), 1)
            for owner, slot, value in (
                ('System.Drawing.Image', 43, {}),
                ('System.IO.MemoryStream', 1, ['System.Object']),
            ):
                invalid = copy.deepcopy(metadata)
                invalid[owner][slot] = value
                info.write_text(json.dumps(invalid), encoding='utf-8')
                case.write_text(guarded, encoding='utf-8')
                self.assertEqual(self.run_case(case), 1)

    def test_inherited_image_getter_requires_unique_nominal_property_and_scope(self):
        source, metadata = self.fixture('inherited_image_getter_extension')
        source = source.replace('public byte[] Value { get; set; }', 'public byte[] Value { get; set; } // target:value')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'getter.cs.fixture'
            info = case.with_name('getter.json')
            info.write_text(json.dumps(metadata), encoding='utf-8')
            case.write_text(source, encoding='utf-8')
            self.assertEqual(self.run_case(case), 2)
            guarded = source.replace('// call:resize', '// write:value').replace('// call:format', '// skip')
            for slot, value in ((24, {}), (4, {'Image': '@external::System.Drawing.Bitmap'})):
                invalid = copy.deepcopy(metadata)
                invalid['System.Windows.Forms.PictureBox'][slot] = value
                info.write_text(json.dumps(invalid), encoding='utf-8')
                case.write_text(guarded, encoding='utf-8')
                self.assertEqual(self.run_case(case), 2)
            invalid = copy.deepcopy(metadata)
            invalid['System.Object'][22].extend(['ResizeBytes', 'GetFormat'])
            invalid['System.Object'][26].update({'ResizeBytes': ['E'], 'GetFormat': ['E']})
            info.write_text(json.dumps(invalid), encoding='utf-8')
            case.write_text(guarded, encoding='utf-8')
            self.assertEqual(self.run_case(case), 2)

    def test_bare_image_receiver_selects_cli_getter_metadata(self):
        import subprocess
        from unittest.mock import patch
        from csharp_syntax_index import build_index
        from query_index import Index
        source, metadata = self.fixture('inherited_image_getter_extension')
        # No ".Image" token is present; the getter must be selected from
        # the receiver's bare syntax without depending on another file.
        self.assertNotIn('.Image', source)
        types = {name: (kind, tuple(bases), frozenset(members), indexer, *tail)
                 for name, (kind, bases, members, indexer, *tail) in metadata.items()}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project, evidence = root / 'Case.csproj', root / 'msbuild.json'
            project.write_text('<Project/>', encoding='utf-8')
            (root / 'Case.cs').write_text(source, encoding='utf-8')
            (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n', encoding='utf-8')
            (root / 'Ref.dll').write_bytes(b'metadata stub')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                         'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            evidence.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                          'DefineConstants': ''},
                                           'Items': {'Compile': [{'Identity': 'Case.cs'}],
                                                     'ReferencePath': [{'Identity': 'Ref.dll'}]}}), encoding='utf-8')
            def metadata_for_names(items, path, names, **options):
                self.assertIn('Image', names)
                return types, {}
            with patch('csharp_syntax_index.reference_types', side_effect=metadata_for_names):
                idx = Index(build_index(project, evidence))
            entry = idx.type_entries['E.Extensions']
            shard = idx.verified_shard((idx.path.parent / entry[1]).resolve(), entry[5])
            for member_name in ('ResizeBytes', 'GetFormat'):
                usage = [idx.findusage('E.Extensions#' + str(i))['total']
                         for i, row in enumerate(shard['Members']) if row[0].partition('(')[0] == '.' + member_name]
                self.assertEqual(sum(usage), 1)

    def test_static_setter_vector_requires_exact_type_and_value(self):
        source = (self.root / 'tests/binding/static_setter_vector_initializer.cs.fixture').read_text(encoding='utf-8')
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'setter.cs.fixture'
            case.write_text(source, encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)
            guarded = source.replace('// call:deserialize', '// skip')
            for bad in (
                guarded.replace('byte[] Data', 'object Data'),
                guarded.replace('Deserialize(value)', 'Deserialize(data: value)'),
                guarded.replace('Collection replacement', 'Collection Collection = null; Collection replacement'),
            ):
                case.write_text(bad, encoding='utf-8')
                self.assertEqual(self.run_case(case), 1)


if __name__ == '__main__':
    unittest.main()
