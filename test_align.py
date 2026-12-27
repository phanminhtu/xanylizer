import codecs
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from align import align, width


class AlignTests(unittest.TestCase):
    def check(self, before, expected):
        after = align(before.encode())
        self.assertEqual(after.decode(), expected)
        self.assertEqual(align(after), after)

    def test_locals_statements_and_breaks(self):
        self.check('var a=1;\nvar price=2;\n\nx=3;\nlongName=4;\n// end\na=1;',
                   'var a     = 1;\nvar price = 2;\n\nx        = 3;\nlongName = 4;\n// end\na=1;')

    def test_declarations(self):
        self.check('''enum E {
 A=1,
 Long=2
}
class C {
 int x=1;
 int abc=2;
 int X {get;}=1;
 int ABC {get;}=2;
 int F()=>1;
 int Long()=>2;
}''','''enum E {
 A    = 1,
 Long = 2
}
class C {
 int x   = 1;
 int abc = 2;
 int X {get;}   = 1;
 int ABC {get;} = 2;
 int F()    => 1;
 int Long() => 2;
}''')

    def test_initializer(self):
        self.check('var obj=new C {\n A=1,\n Price=2\n};',
                   'var obj=new C {\n A     = 1,\n Price = 2\n};')

    def test_unchanged(self):
        text = '''if (a==b || x!=y || a>=b || x<=y) {
 a+=1;
 bb-=2;
 a??=b;
 // a=1;
 // abc=2;
 string s="a=1; // =>";

 string t=@"foo
 a=1;
 bb=2;
 ";
}'''
        self.check(text, text)

    def test_comments_after_assignment(self):
        self.check('a=1;//ngắn\nabc =100;   //  x=y => z',
                   'a   = 1;   //ngắn\nabc = 100; //  x=y => z')

    def test_lambda_and_switch(self):
        self.check('Func<int,int> f=x=>1;\nFunc<int,int> abc=xyz=>2;',
                   'Func<int,int> f   = x   => 1;\nFunc<int,int> abc = xyz => 2;')
        self.check('var a=n switch {\n 1=>1,\n 222=>3\n};',
                   'var a=n switch {\n 1   => 1,\n 222 => 3\n};')

    def test_tabs_and_unicode(self):
        self.assertEqual(width('a\tđồ界'.encode(), 4), 8)
        self.check('\tvar Đỗ=1;\n\tvar tiền=2;', '\tvar Đỗ   = 1;\n\tvar tiền = 2;')
        self.check('x=1;\n  yyy=2;', 'x=1;\n  yyy=2;')

    def test_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / 'A.cs'
            before = codecs.BOM_UTF8 + b'int a=1;\r\nint ab=2;\r\n'
            file.write_bytes(before)
            cmd = [sys.executable, str(Path(__file__).with_name('staranalyzer.py').resolve()),
                   'align', '--root', temp, '--file', 'A.cs']
            diff = subprocess.check_output(cmd + ['--preview'])
            self.assertEqual(file.read_bytes(), before)
            apply = cmd + ['--apply', diff.decode().split()[-1]]
            file.write_bytes(before + b' ')
            self.assertNotEqual(subprocess.run(apply, capture_output=True).returncode, 0)
            file.write_bytes(before)
            self.assertEqual(json.loads(subprocess.check_output(apply)), {'files': 1})
            self.assertEqual(file.read_bytes(), codecs.BOM_UTF8 + b'int a  = 1;\r\nint ab = 2;\r\n')
            self.assertEqual(json.loads(subprocess.check_output(cmd)), {'files': 0})

    def test_project_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'Star.csproj').write_text(
                '<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003">'
                '<ItemGroup><Compile Include="src\\Active.cs" /></ItemGroup></Project>')
            (root / 'src').mkdir()
            (root / 'src/Active.cs').write_text('int a=1;\nint abc=2;')
            (root / 'Legacy.cs').write_text('class C { void _Lambda$__100() {} }')
            subprocess.run(['git', 'init', '-q', temp], check=True)
            subprocess.run(['git', '-C', temp, 'add', '.'], check=True)
            cmd = [sys.executable, str(Path(__file__).with_name('staranalyzer.py').resolve())]
            for action in (['align'], ['replace', '--search', 'F($value$)']):
                args = cmd + action + ['--root', temp]
                result = subprocess.run(args, capture_output=True, check=True)
                self.assertIn(b'1 tracked Compile files', result.stderr)
                for scope in (['--all-tracked'], ['--file', 'Legacy.cs']):
                    result = subprocess.run(args + scope, capture_output=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b'Legacy.cs', result.stderr)
                    self.assertIn(b'line 1', result.stderr)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            align(b'class C { int a=; int b=1; }')


if __name__ == '__main__':
    unittest.main()
