import codecs
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from replace_code import apply, prepare, token


class ReplaceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.a = self.root / 'a.cs'
        self.b = self.root / 'b.cs'
        self.a.write_bytes(codecs.BOM_UTF8 + 'Phòng A\r\nA\r\n'.encode())
        self.b.write_bytes(b'A B')
        self.edit = dict(file='a.cs', old='A', new='B', count=2)
        self.plan = [self.edit, dict(self.edit, file='b.cs', count=1)]

    def test_cli(self):
        def run(*args):
            return subprocess.check_output(
                [sys.executable, str(Path(__file__).with_name('replace_code.py').resolve()),
                 '-', '--root', str(self.root), *args], input=json.dumps(self.plan).encode())
        before = self.a.read_bytes()
        preview = run()
        self.assertIn('Phòng B'.encode(), preview)
        self.assertEqual(self.a.read_bytes(), before)
        result = run('--apply', preview.decode().split()[-1])
        self.assertEqual(json.loads(result), {'files': 2, 'replacements': 3})
        self.assertEqual(self.a.read_bytes(), before.replace(b'A', b'B'))
        self.assertEqual(self.b.read_bytes(), b'B B')

    def test_original_offsets(self):
        edits = self.plan + [dict(file='b.cs', old='B', new='C', count=1)]
        self.assertEqual(prepare(self.root, edits)[self.b][1], b'B C')

    def test_multiline(self):
        edits = [dict(self.edit, old='A\nA', new='B\nC', count=1)]
        self.assertTrue(prepare(self.root, edits)[self.a][1].endswith(b'B\r\nC\r\n'))

    def test_reject(self):
        for edit in [dict(count=3), dict(file='../a.cs'), dict(file='.git/config'),
                     dict(old=''), dict(new='A'), dict(count=True), dict(symbol='X#0'), {}]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                prepare(self.root, self.plan + [dict(self.edit, **edit)])

    def test_stale_preview(self):
        digest = token(self.root, prepare(self.root, self.plan))
        self.b.write_bytes(b'A C')
        with self.assertRaises(ValueError):
            apply(self.root, prepare(self.root, self.plan), digest)
        self.assertEqual(self.b.read_bytes(), b'A C')

    def test_rollback(self):
        changes = prepare(self.root, self.plan)
        with patch('replace_code.os.replace') as replace:
            def move(src, dst):
                if dst == self.b:
                    raise OSError('busy')
                Path(src).rename(dst)
            replace.side_effect = move
            with self.assertRaises(OSError):
                apply(self.root, changes, token(self.root, changes))
        self.assertEqual(self.a.read_bytes(), changes[self.a][0])
        self.assertEqual(set(self.root.iterdir()), {self.a, self.b})

    def test_index(self):
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=self.root).strip()
        self.b.write_bytes('😀A A'.encode())
        git('init', '-q')
        git('add', '.')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'fixture')
        folder = self.root / 'analysis-out'
        folder.mkdir()
        row = ['.Run()', 'Method', [], None, 0, None, None, [], None, [[0, 1, 3, 1, 4]]]
        shard = json.dumps(dict(Type='T', Members=[row], Strings=[], Files=['b.cs'])).encode()
        (folder / 'T.json').write_bytes(shard)
        index = dict(Format=2, Revision=2, FingerprintMode='project-tree-v2', Engine='Roslyn',
                     SourceFingerprint=hashlib.sha256(git('ls-tree', '-r', 'HEAD')).hexdigest(),
                     SourceCommit=git('rev-parse', 'HEAD').decode(), IsDirty=False,
                     Kinds=[], CompilerErrors=[], WorkspaceDiagnostics=[], UnresolvedCandidates=0,
                     Types=[['T', 'T.json', [], None, None, hashlib.sha256(shard).hexdigest()]],
                     SymbolKinds={}, FileCount=2, SymbolCount=1, ReferenceCount=0)
        (folder / 'index.json').write_text(json.dumps(index))
        plan = [dict(symbol='T#0', old='A', new='B', count=1)]
        self.assertEqual(prepare(self.root, plan)[self.b][1], '😀B A'.encode())
        self.b.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Stale index'):
            prepare(self.root, plan)


if __name__ == '__main__':
    unittest.main()
