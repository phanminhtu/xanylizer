import runpy
from pathlib import Path
import unittest

compare = runpy.run_path(str(Path(__file__).parent / 'tools/compare-csharp-catalog.py'))['compare_declarations']


class CompareCatalogTests(unittest.TestCase):
    def test_positions_names_and_unverified_generics(self):
        source = [('a.cs', 1, 5, 'N.Outer+Inner'), ('a.cs', 2, 5, 'N.G`1'),
                  ('a.cs', 3, 5, 'N.Wrong'), ('a.cs', 4, 5, 'N.Extra')]
        indexed = [('a.cs', 1, 5, 'N.Outer.Inner'), ('a.cs', 2, 5, 'N.G<T>'),
                   ('a.cs', 3, 5, 'N.Right'), ('b.cs', 1, 5, 'N.Missing')]
        result = compare(source, indexed)
        self.assertEqual(result['matched_positions'], 3)
        self.assertEqual(result['name_unverified'], 1)
        self.assertEqual(len(result['name_mismatches']), 1)
        self.assertEqual(result['roslyn_only'][0]['names'], ['N.Missing'])
        self.assertEqual(result['catalog_only'][0]['names'], ['N.Extra'])
