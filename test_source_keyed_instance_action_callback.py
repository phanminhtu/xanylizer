import json
from pathlib import Path
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
run_case = runpy.run_path(str(ROOT / 'tools/test-binding-cases.py'))['run_case']

class SourceKeyedInstanceActionTests(unittest.TestCase):
    def test_missing_base_and_competing_action_group_abstain(self):
        source = """using System;
using System.Collections.ObjectModel;
namespace N {
    public class Item { public string Name { get; set; } } // target:name
    public class Items<T> : KeyedCollection<long,T> {
        protected override long GetKeyForItem(T item) => 0;
        public void ForEach(Action<T> action) {} // target:action
    }
    class Reader {
        public void Run(Items<Item> items) {
            items.ForEach(item => Console.WriteLine(item.Name)); // read:name
        }
    }
}
"""
        fixture = ROOT / 'tests/binding/source_keyed_instance_action_callback.json'
        metadata = json.loads(fixture.read_text())
        for problem in ('base', 'competing'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                text = source
                if problem == 'base':
                    data['System.Collections.ObjectModel.KeyedCollection`2'] = data['System.Collections.ObjectModel.KeyedCollection`2'][:7]
                else:
                    text = text.replace('public void ForEach(Action<T> action) {} // target:action',
                                        'public void ForEach(Action<T> action) {} // target:action\n        public void ForEach(Action<object> action) {}')
                    text = text.replace('// read:name','// skip')
                file.write_text(text)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 1)

if __name__ == '__main__':
    unittest.main()
