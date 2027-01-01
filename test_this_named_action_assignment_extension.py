import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest


class ThisNamedActionAssignmentTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        fixture = root / 'tests/python-binding/this_named_action_assignment_extension.cs.fixture'
        self.source = fixture.read_text(encoding='utf-8')
        self.metadata = json.loads(fixture.with_name('this_named_action_assignment_extension.json').read_text(encoding='utf-8'))
        self.run_case = runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case']

    def check(self, source, metadata):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'named.cs.fixture'
            case.write_text(source, encoding='utf-8')
            case.with_name('named.json').write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(self.run_case(case), 1)

    def test_named_assignment_shape(self):
        self.check(self.source, self.metadata)
        self.check(self.source.replace('interval: 100, force: final', 'force: final, interval: 100'), self.metadata)
        guarded = self.source.replace('// call:action', '// skip')
        for source in (
            guarded.replace('key: $"Widget_{part}"', 'wrong: $"Widget_{part}"'),
            guarded.replace('interval: 100', 'interval: 100L'),
            guarded.replace('force: final', 'force: part'),
            guarded.replace('update: () =>', 'update: async () =>'),
            guarded.replace('Controls[part].Text = val', 'Controls[part].Text'),
            guarded.replace('Controls[part].Text = val', 'Controls[val].Text = val'),
            guarded.replace('Controls[part].Text = val', 'Controls[part].Text = 1'),
            guarded.replace('this Control host', 'this object host'),
            guarded.replace('key: $"Widget_{part}"', 'key: $"Widget_{part}_{val}"'),
            guarded.replace('Action update', 'Func<string> update'),
            guarded.replace('static class Extensions {', 'static class Extensions { public static void RefreshLater(this Control host, string key, Func<string> update, int interval=100, bool force=false) {}'),
        ):
            self.check(source, self.metadata)

    def test_class_chain_and_competing_cli_names(self):
        guarded = self.source.replace('// call:action', '// skip')
        for owner, slot, value in (
            ('System.Windows.Forms.Control', 2, ['RefreshLater']),
            ('System.Windows.Forms.UserControl', 1, ['System.Object']),
            ('System.Action', 19, None),
        ):
            invalid = copy.deepcopy(self.metadata)
            invalid[owner][slot] = value
            self.check(guarded, invalid)
        invalid = copy.deepcopy(self.metadata)
        invalid['System.Object'][22].append('RefreshLater')
        invalid['System.Object'][26]['RefreshLater'] = ['N']
        self.check(guarded, invalid)


if __name__ == '__main__':
    unittest.main()
