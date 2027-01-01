import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('binding_cases', ROOT / 'tools/test-binding-cases.py')
CASES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CASES)


class ConstructedLocalListSelectTests(unittest.TestCase):
    def check(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'guard.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('guard.json').write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(CASES.run_case(case), 1)

    def test_disjoint_or_unknown_extension_not_guessed(self):
        case = ROOT / 'tests/binding/constructed_local_list_select_member.cs.fixture'
        metadata = json.loads(case.with_name('constructed_local_list_select_member.json').read_text())
        source = case.read_text().replace('// read:name', '// skip')
        # A nearer source extension supplies a different lambda parameter type.
        competitor = source.replace('    public class Store {', '''
    public class Other { public string Name { get; set; } }
    public static class Extensions {
        public static string Select(this List<Item> rows, System.Func<Other,string> selector) => "";
    }
    public class Store {''')
        self.check(competitor, metadata)
        # Without complete CLI selector inventory the global source name
        # collision cannot be dismissed merely from the declared List type.
        metadata['System.Linq.Enumerable'][31].pop('Select')
        self.check(source, metadata)

    def test_created_local_requires_exact_lexical_declaration(self):
        case = ROOT / 'tests/binding/constructed_local_list_select_member.cs.fixture'
        metadata = json.loads(case.with_name('constructed_local_list_select_member.json').read_text())
        source = case.read_text().replace('// read:name', '// skip')
        self.check(source.replace('new List<Item>()', 'Create()').replace(
            '    public class Store {', '    public class Store { List<Item> Create() => null;'), metadata)



if __name__ == '__main__':
    unittest.main()
