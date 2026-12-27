import codecs
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from replace_pattern import prepare, export_types


class PatternTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.file = self.root / 'Demo.cs'

    def edit(self, code, search, replacement):
        self.file.write_bytes(code.encode())
        changes, hits = prepare(self.root, ['Demo.cs'], search, replacement, {})
        return changes[self.file][1].decode(), len(hits)

    def test_nested_and_trivia(self):
        code = '''class Demo {
            // !string.IsNullOrEmpty(row.Name)
            string s = "!string.IsNullOrEmpty(row.Name)";
            bool M() => !string . IsNullOrEmpty(GetName(F(1, 2))) &&
                !string.IsNullOrEmpty(flag ? row.Name : other);
        }'''
        output, count = self.edit(code, '!string.IsNullOrEmpty($value$)', '$value$.NotNull()')
        self.assertEqual(count, 2)
        self.assertIn('GetName(F(1, 2)).NotNull()', output)
        self.assertIn('(flag ? row.Name : other).NotNull()', output)
        self.assertEqual(output.count('!string.IsNullOrEmpty'), 2)

    def test_repeated(self):
        output, count = self.edit('class C{bool M()=>Eq(a,a) || Eq(a,b);}',
                                  'Eq($x$,$x$)', 'Same($x$)')
        self.assertEqual(count, 1)
        self.assertIn('Same(a) || Eq(a,b)', output)

    def test_arguments_type_and_identifier(self):
        output, count = self.edit('class C{object M()=>new List<int>(F(1,2), x);}',
                                  'new $type$($arguments$)', 'Make<$type$>($arguments$)')
        self.assertIn('Make<List<int>>(F(1,2), x)', output)
        output, count = self.edit('class C{void M(){a.Run(); b.Run(F(x,y)); Get().Run();}}',
                                  '$identifier$.Run($arguments$)', '$identifier$.Go($arguments$)')
        self.assertEqual(count, 2)
        self.assertIn('a.Go(); b.Go(F(x,y)); Get().Run()', output)

    def test_statement(self):
        output, count = self.edit('class C{void M(){if (Ready()) { A(); B(); }}}',
                                  'if ($condition$) $statement$', 'if (Ok($condition$)) $statement$')
        self.assertIn('if (Ok(Ready())) { A(); B(); }', output)

    def test_invalid_or_overlapping(self):
        self.file.write_bytes(b'class C{object M()=>F(F(x));}')
        for before, after in [('F($x$)', 'G($x$)'), ('F($x$)', 'G($y$)'),
                              ('F($x$)', 'G('), ('$x$', 'G($x$)'), ('F($arguments$,b)', 'G()')]:
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                prepare(self.root, ['Demo.cs'], before, after, {})

    def test_type_snapshot(self):
        code = 'class C{string M()=>/*😀*/a.Primary.Name+b.Primary.Name;}'
        raw = codecs.BOM_UTF8 + code.encode()
        self.file.write_bytes(raw)
        def column(name):
            return 1 + len(code[:code.index(name + '.Primary')].encode('utf-16-le')) // 2
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=self.root).strip()
        git('init', '-q')
        git('add', '.')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'fixture')
        folder = self.root / 'analysis-out'
        folder.mkdir()
        shard = json.dumps(dict(Files=['Demo.cs'], Members=[['a', 'Field', [], 0], ['b', 'Field', [], 1]],
                                Strings=['Star.Table', 'Other'], References=[
                                    [0, 0, 1, column('a'), 0, 1], [1, 0, 1, column('b'), 0, 1]])).encode()
        (folder / 'T.json').write_bytes(shard)
        manifest = dict(Format=2, Revision=3, Engine='Roslyn', FingerprintMode='project-tree-v2',
                        SourceFingerprint=hashlib.sha256(git('ls-tree','-r','HEAD')).hexdigest(),
                        Types=[['C', 'T.json', None, [], None, hashlib.sha256(shard).hexdigest()]])
        (folder / 'index.json').write_text(json.dumps(manifest))
        path = self.root / 'types.json'
        args = (self.root, ['Demo.cs'], '$table$.Primary.Name', '$table$.PrimaryName', {'table':'Star.Table'})
        local = prepare(*args)
        export_types(self.root, ['Demo.cs'], path)
        snapshot = json.loads(path.read_bytes())
        result = prepare(*args, snapshot)
        self.assertEqual(local, result)
        self.assertIn(b'a.PrimaryName+b.Primary.Name', result[0][self.file][1])
        self.file.write_bytes(raw + b' ')
        with self.assertRaisesRegex(ValueError, 'Stale'):
            prepare(*args, snapshot)

    def test_cli(self):
        raw = codecs.BOM_UTF8 + b'class C{string M()=>row.Primary.Name;}\r\n'
        self.file.write_bytes(raw)
        cmd = [sys.executable, str(Path(__file__).with_name('staranalyzer.py').resolve()),
               'replace', '--file', 'Demo.cs', '--search', '$table$.Primary.Name',
               '--replace', '$table$.PrimaryName']
        result = subprocess.check_output(cmd + ['--preview'], cwd=self.root)
        self.assertEqual(self.file.read_bytes(), raw)
        apply = cmd + ['--apply', result.decode().split()[-1]]
        self.file.write_bytes(raw + b' ')
        self.assertNotEqual(subprocess.run(apply, cwd=self.root, capture_output=True).returncode, 0)
        self.file.write_bytes(raw)
        self.assertEqual(json.loads(subprocess.check_output(apply, cwd=self.root))['replacements'], 1)
        self.assertEqual(self.file.read_bytes(), raw.replace(b'Primary.Name', b'PrimaryName'))


if __name__ == '__main__':
    unittest.main()
