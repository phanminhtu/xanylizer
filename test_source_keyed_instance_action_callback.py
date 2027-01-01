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

class ClosedGenericActionForwardTests(unittest.TestCase):
    def test_incomplete_or_competing_forwarding_abstains(self):
        fixture = ROOT / 'tests/binding/source_closed_generic_action_forward.cs.fixture'
        source = fixture.read_text().replace('// call:visit','// skip').replace('// call:add','// skip')
        metadata = json.loads(fixture.with_name('source_closed_generic_action_forward.json').read_text())
        for problem in ('base','competing_slot','other_receiver','body_extra','competing_action'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                file = Path(directory) / 'guard.cs.fixture'
                data = json.loads(json.dumps(metadata))
                text = source
                if problem == 'base':
                    data['System.Collections.ObjectModel.KeyedCollection' + chr(96) + '2'] = data['System.Collections.ObjectModel.KeyedCollection' + chr(96) + '2'][:7]
                elif problem == 'competing_slot':
                    text = text.replace('public bool AddIfMissing(T item, bool first=true, bool second=false)', 
                        'public bool AddIfMissing(object item, bool first=true, bool second=false) => false;\n        public bool AddIfMissing(T item, bool first=true, bool second=false)')
                elif problem == 'other_receiver':
                    text = text.replace('public class Item {}','public class BaseItem {}\n    public class Item : BaseItem {}')
                    text = text.replace('class Reader {','class OtherHolder { public Group<BaseItem> Cols { get; } = new Group<BaseItem>(); }\n    class Reader {')
                    text = text.replace('Holder source, Holder destination','Holder source, OtherHolder destination')
                elif problem == 'body_extra':
                    text = text.replace('destination.Cols','Console.WriteLine(item);\n                destination.Cols')
                else:
                    text = text.replace('public void Visit(Action<T> action) {}','public void Visit(Action<object> action) {}\n        public void Visit(Action<T> action) {}')
                file.write_text(text)
                file.with_name('guard.json').write_text(json.dumps(data))
                self.assertEqual(run_case(file), 2)

if __name__ == '__main__':
    unittest.main()
