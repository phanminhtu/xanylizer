import codecs
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from csharp_syntax import analyze


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class CSharpSyntaxTests(unittest.TestCase):
    def test_declarations_and_lexical_owners(self):
        source = b'''global using X = A.B;
namespace Demo;
[Attr] public partial record R<T>(T Value)
{
    public event Action E;
    int a, b;
    public int this[int i] => 0;
    public R() : this(default) {}
    public void M<U>(ref U x) { int F() => 1; var f = y => y + 1; }
    class Nested {}
}
'''
        result = analyze(source)
        self.assertTrue(result['parse_ok'], result['diagnostics'])
        rows = {(d['kind'], d['name'], d['owner']) for d in result['declarations']}
        for row in [('namespace', 'Demo', None), ('record', 'R', 'Demo'),
                    ('field', 'a', 'Demo.R'), ('field', 'b', 'Demo.R'),
                    ('event', 'E', 'Demo.R'), ('indexer', 'this', 'Demo.R'),
                    ('method', 'M', 'Demo.R'), ('local_function', 'F', 'Demo.R.M'),
                    ('lambda_parameter', 'y', 'Demo.R.M'), ('class', 'Nested', 'Demo.R')]:
            self.assertIn(row, rows)
        using = result['declarations'][0]
        self.assertEqual((using['name'], using['alias'], using['global_using']), ('A.B', 'X', True))

    def test_byte_spans_preserve_bom_encoding_and_crlf(self):
        source = 'namespace A;\r\nclass Tếst { string Name; }\r\n'
        for codec, bom in [('utf-8', codecs.BOM_UTF8), ('utf-16-le', codecs.BOM_UTF16_LE),
                           ('utf-16-be', codecs.BOM_UTF16_BE)]:
            with self.subTest(codec=codec):
                raw = bom + source.encode(codec)
                result = analyze(raw)
                self.assertTrue(result['parse_ok'], result['diagnostics'])
                self.assertTrue(result['bom'])
                item = next(d for d in result['declarations'] if d['kind'] == 'class')
                span = item['name_span']
                self.assertEqual(raw[span['start_byte']:span['end_byte']].decode(codec), 'Tếst')
                self.assertEqual(span['start_line'], 2)

    def test_nested_namespaces_and_preprocessor(self):
        result = analyze(b'#define X\n#if X\nnamespace A { namespace B { record struct R(int X); } }\n#endif\n')
        self.assertTrue(result['parse_ok'], result['diagnostics'])
        rows = {(d['kind'], d['name'], d['owner']) for d in result['declarations']}
        self.assertIn(('record_struct', 'R', 'A.B'), rows)
        self.assertIn(('preprocessor', 'if', None), rows)
        self.assertIn(('preprocessor', 'endif', None), rows)

    def test_extension_and_operators_are_syntax_only(self):
        result = analyze(b'''static class E { public static int M(this string s) => 0; }
class A { public static A operator +(A x, A y) => x;
public static implicit operator int(A x) => 1; }''')
        self.assertTrue(result['parse_ok'], result['diagnostics'])
        rows = {(d['kind'], d['name']): d for d in result['declarations']}
        self.assertTrue(rows['method', 'M']['this_parameter'])
        self.assertIn(('operator', '+'), rows)
        self.assertIn(('conversion_operator', 'implicit operator int'), rows)
        self.assertFalse(result['semantic'])

    def test_accessor_and_expression_getter_positions(self):
        source = b'class A { int P { get; private set; } int this[int i] => Rows[i]; int Q => (1 + 2); }'
        result = analyze(source)
        self.assertTrue(result['parse_ok'], result['diagnostics'])
        rows = [(d['kind'], d['name'], d['owner'], source[d['name_span']['start_byte']:d['name_span']['end_byte']])
                for d in result['declarations'] if d['kind'] in ('accessor', 'expression_accessor', 'indexer')]
        self.assertIn(('accessor', 'get', 'A.P', b'get'), rows)
        self.assertIn(('accessor', 'set', 'A.P', b'set'), rows)
        self.assertIn(('indexer', 'this', 'A', b'this'), rows)
        self.assertIn(('expression_accessor', 'get', 'A.this', b'Rows'), rows)
        self.assertIn(('expression_accessor', 'get', 'A.Q', b'('), rows)

    def test_local_declarations(self):
        result = analyze(b'''class A { void M() { int a=1,b=2;
for(int i=0;i<2;i++) {} foreach(var item in xs) {}
try {} catch(Exception error) {} if (x is int n) {} M(out var value); } }''')
        self.assertTrue(result['parse_ok'], result['diagnostics'])
        locals = {d['name'] for d in result['declarations'] if d['kind'] == 'local'}
        self.assertEqual(locals, {'a', 'b', 'i', 'item', 'error', 'n', 'value'})

    def test_errors_do_not_claim_complete(self):
        result = analyze(b'namespace { class { int ; }')
        self.assertFalse(result['parse_ok'])
        self.assertTrue(result['diagnostics'])
        with self.assertRaises(ValueError):
            analyze(codecs.BOM_UTF32_LE + 'class A {}'.encode('utf-32-le'))
        with self.assertRaises(UnicodeError):
            analyze(b'\xffinvalid')

    def test_contextual_async_identifier_in_conditional(self):
        source = ('class A { async Task Run() { await F(); } '
                  'void M(bool async) { var value = async ? 1 : 2; } }')
        for codec, bom in [('utf-8', codecs.BOM_UTF8), ('utf-16-le', codecs.BOM_UTF16_LE),
                           ('utf-16-be', codecs.BOM_UTF16_BE)]:
            with self.subTest(codec=codec):
                raw = bom + source.encode(codec)
                result = analyze(raw)
                self.assertTrue(result['parse_ok'], result['diagnostics'])
                parameter = next(d for d in result['declarations']
                                 if d['kind'] == 'parameter' and d['name'] == 'async')
                span = parameter['name_span']
                self.assertEqual(raw[span['start_byte']:span['end_byte']].decode(codec), 'async')
        self.assertFalse(analyze(b'class A { void M(bool async) { var x = async ? 1 : ; } }')['parse_ok'])

    def test_cli_pages_and_filters(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'A.cs'
            path.write_text('class A { void M() {} void N() {} }', encoding='utf-8')
            cli = Path(__file__).with_name('xanylizer.py')
            output = subprocess.check_output([sys.executable, str(cli), 'syntax', str(path),
                                              '--kind', 'method', '--limit', '1', '--offset', '1'])
            result = json.loads(output)
            self.assertEqual(result['total'], 2)
            self.assertEqual(result['declarations'][0]['name'], 'N')


if __name__ == '__main__':
    unittest.main()
