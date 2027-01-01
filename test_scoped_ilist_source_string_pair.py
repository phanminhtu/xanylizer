import copy
import json
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest

from csharp_assembly_cache import AssemblyMetadataCache, _decode
from csharp_assembly_types import ExtensionInventory


class ScopedIListSourceStringPairTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/binding/scoped_ilist_source_string_pair.cs.fixture'
        self.source = fixture.read_text(encoding='utf-8')
        self.metadata = json.loads(fixture.with_name('scoped_ilist_source_string_pair.json').read_text(encoding='utf-8'))
        self.run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']
        self.definition = 'System.Collections.Generic.IList' + chr(96) + '1'

    def check(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'ilist.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('ilist.json').write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)

    def test_exact_scoped_indexer_and_source_getters(self):
        self.check(self.source, self.metadata)
        guarded = self.source.replace('// call:merge', '// read:name')
        for source in (
            guarded.replace('for(int i', 'for(long i'),
            guarded.replace('items[i].Name', 'items[0].Name'),
            guarded.replace('items[i].Name', 'items[i + 1].Name'),
            guarded.replace('Merge(source.Name,items[i].Name)', 'Merge(left:source.Name,right:items[i].Name)'),
            guarded.replace('public string Name', 'public object Name'),
        ):
            self.check(source, self.metadata)
        for owner, slot, value in (
            (self.definition, 17, None),
            (self.definition, 17, 1),
            ('System.Collections.Generic.ICollection' + chr(96) + '1', 3, 'object'),
        ):
            invalid = copy.deepcopy(self.metadata)
            invalid[owner][slot] = value
            self.check(guarded, invalid)

    def test_metadata_slot_cache_validation_and_roundtrip(self):
        row = self.metadata[self.definition]
        self.assertEqual(row[17], 0)
        decoded, _ = _decode(json.dumps([{self.definition: row}, None, None, None]), False)
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            key, selected = 'a' * 64, {'Name'}
            cache.put(key, selected, decoded, ExtensionInventory())
            restored, _ = cache.get(key, selected)
            self.assertEqual(restored, decoded)
            self.assertEqual(cache.hits, 1)
        for owner, value in ((self.definition, 1), ('Other.IList' + chr(96) + '1', 0)):
            invalid = copy.deepcopy(row)
            invalid[17] = value
            with self.assertRaisesRegex(ValueError, 'metadata type row'):
                _decode(json.dumps([{owner: invalid}, None, None, None]), False)


if __name__ == '__main__':
    unittest.main()
