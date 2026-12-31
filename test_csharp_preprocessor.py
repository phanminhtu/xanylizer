import codecs
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from csharp_preprocessor import condition, preprocess, scan_line, symbol_names
from csharp_index_evidence import compiler_evidence, verify_compiler_source
from csharp_type_catalog import type_catalog
from csharp_type_uses import type_uses


class PreprocessorTests(unittest.TestCase):
    def test_plain_token_runs_preserve_lexical_boundaries(self):
        cases = (
            (' \t\u00a0\u2003', None, (None, False)),
            ('   int café = 4; \u2003', None, (None, True)),
            ('\u00a0 // text', None, (None, False)),
            ('int café = 4; /* open', None, ('comment', True)),
            ('end */   ', 'comment', (None, False)),
            ('end */  int x; // tail', 'comment', (None, True)),
            ('int x = 1; string s = @"hello', None, ('verbatim', True)),
            ('end"; char c = \'x\'; /* open', 'verbatim', ('comment', True)),
            ('int x = 1; string s = $"{x}"; // tail', None, (None, True)),
            ('int x = 1; string s = $"""', None, (('interpolated_raw', 3), True)),
            ('hello {x}"""; /* open', ('interpolated_raw', 3), ('comment', True)),
            ('string s = """', None, (3, True)),
            ('end"""; string v = @$"text', 3, ('interpolated_verbatim', True)),
            ('hello {x}"; // tail', 'interpolated_verbatim', (None, True)),
        )
        for line, state, expected in cases:
            with self.subTest(line=line, state=state):
                self.assertEqual(scan_line(line, state), expected)
        for line in ('int x; $$"""', 'int x; "unterminated', "int x; 'unterminated"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                scan_line(line, None)
        with self.assertRaisesRegex(ValueError, 'late #define'):
            preprocess(b'int x; // ordinary text\n#define LATE\n', set())

    def test_expressions_and_precedence(self):
        symbols = symbol_names('DEBUG;A,B')
        for expression, expected in [('A && !C || false', True), ('false == false && A', True),
                                     ('!A == false', True), ('A != B', False),
                                     ('!(A || B) && true', False), ('false && A || true', True)]:
            self.assertEqual(condition(expression, symbols), expected, expression)
        for expression in ('', 'A & B', 'A ||', '(A', 'A B', 'A && (B + C)'):
            with self.assertRaises(ValueError, msg=expression):
                condition(expression, symbols)
        with self.assertRaises(ValueError):
            symbol_names('A;$(Other)')

    def test_nested_branches_defines_and_byte_offsets(self):
        source = ('#define LOCAL\r\n#undef DEBUG\r\n#if DEBUG\r\ninvalid {\r\n'
                  '#elif LOCAL && !DEBUG\r\n#if OTHER\r\nclass Wrong {}\r\n'
                  '#else // comment\r\nclass Đúng {}\r\n#endif\r\n'
                  '#else\r\nclass Other {}\r\n#endif\r\n')
        for codec, bom in [('utf-8', b''), ('utf-8', codecs.BOM_UTF8),
                           ('utf-16-le', codecs.BOM_UTF16_LE), ('utf-16-be', codecs.BOM_UTF16_BE)]:
            with self.subTest(codec=codec, bom=bom):
                raw = bom + source.encode(codec)
                projected, evidence = preprocess(raw, {'DEBUG'})
                self.assertEqual(len(projected), len(raw))
                self.assertEqual(projected.index('Đúng'.encode(codec)), raw.index('Đúng'.encode(codec)))
                text = projected.decode(codec)
                self.assertEqual(text.count('\r\n'), source.count('\r\n'))
                self.assertIn('class Đúng', text)
                self.assertNotIn('Wrong', text)
                self.assertEqual(evidence['symbols'], ['DEBUG'])

    def test_directive_text_in_active_comments_and_literals(self):
        source = ('/* comment\n#if NO\n*/\n'
                  'class A { string s = @"hello\n#else\nworld";\n'
                  'string r = """\n#if NO\n"""; }\n'
                  '#if YES\nclass B {}\n#endif\n')
        projected, evidence = preprocess(source.encode(), {'YES'})
        self.assertIn(b'#else', projected)
        self.assertIn(b'#if NO', projected)
        self.assertIn(b'class B', projected)
        self.assertEqual([d['name'] for d in evidence['directives']], ['if', 'endif'])

    def test_rejects_ambiguous_or_invalid_input(self):
        for source in ('#else\n', '#if A\n', '#if A\n#else\n#elif B\n#endif\n',
                       '#if A + B\n#endif\n', 'class A {}\n#define X\n',
                       '#error broken\n', 'var s = $@"{Call(";\n#if X\n#endif\n', '/* unclosed #'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                preprocess(source.encode(), set())

    def test_source_without_directives_needs_no_literal_scan(self):
        raw = b'class A { string s = $@"value {1}"; }'
        projected, evidence = preprocess(raw, set())
        self.assertEqual(projected, raw)
        self.assertEqual(evidence['directives'], [])

    def test_interpolated_verbatim_literals_with_directives_and_quotes(self):
        source = ('class A { string a = $@"hello {{text}} ""quote""\n'
                  '#if NO\n{grid["Count"].Value}";\n'
                  'string b = @$"{Call(@"a""b")}"; }\n'
                  '#if YES\nclass B {}\n#endif\n')
        projected, evidence = preprocess(source.encode(), {'YES'})
        self.assertIn(b'#if NO', projected)
        self.assertIn(b'class B', projected)
        self.assertEqual([d['name'] for d in evidence['directives']], ['if', 'endif'])
        with self.assertRaises(ValueError):
            preprocess(source.replace('{grid["Count"].Value}', '{grid[\n"Count"]}').encode(), {'YES'})

    def test_quoted_expression_with_hash(self):
        source = 'class A { string s = $"{Call("##")}"; }'
        for raw in (source.encode(), codecs.BOM_UTF8 + source.encode()):
            with self.subTest(raw=raw):
                projected, evidence = preprocess(raw, set())
                self.assertEqual(projected, raw)
                self.assertEqual(evidence['directives'], [])

    def test_interpolated_raw_literal_with_directive_text(self):
        source = ('class A { string s = $"""\r'
                  '## Heading {name}\r#if NO\r""" ; }\r'
                  '#if YES\rclass B {}\r#endif\r')
        raw = codecs.BOM_UTF8 + source.encode()
        projected, evidence = preprocess(raw, {'YES'})
        self.assertEqual(len(projected), len(raw))
        self.assertIn(b'#if NO', projected)
        self.assertIn(b'class B', projected)
        self.assertEqual([d['name'] for d in evidence['directives']], ['if', 'endif'])
        with self.assertRaises(ValueError):
            preprocess(raw.replace(b'{name}', b'{name.ToString()}'), {'YES'})

    @unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                         importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
    def test_compiler_index_symbols_and_source_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            source = root / 'A.cs'
            raw = '#if FEATURE\nclass A {}\n#else\nclass B {}\n#endif\n'.encode()
            source.write_bytes(raw)
            def git(*args):
                return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.DEVNULL).strip()
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
            fingerprint = hashlib.sha256(git('ls-tree', '-r', 'HEAD', '--', '.')).hexdigest()
            folder = root / 'analysis-out'
            folder.mkdir()
            index = folder / 'index.json'
            manifest = {'Format': 2, 'Revision': 5, 'FingerprintMode': 'project-tree-v2',
                        'SourceRoot': '..', 'SourceFingerprint': fingerprint, 'IsDirty': False,
                        'Engine': 'Roslyn', 'AnalysisLevel': 'Semantic', 'Project': project.name, 'Types': [],
                        'CompilationFingerprint': 'fixture', 'CSharpOptions': {'LanguageVersion': 'CSharp13',
                        'PreprocessorSymbols': ['FEATURE'], 'UnmappedTrees': 0,
                        'Sources': [{'Path': 'A.cs', 'TextSha256': hashlib.sha256(raw).hexdigest()}]}}
            index.write_text(json.dumps(manifest), encoding='utf-8')
            export = folder / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            result = type_catalog(project, export, index=index)
            self.assertEqual([row['key'] for row in result['types']], ['A'])
            self.assertTrue(result['configuration']['compiler_options_verified'])
            self.assertFalse(result['configuration']['compile_list_verified'])
            _, sources, _ = compiler_evidence(index, project)
            verify_compiler_source(source, codecs.BOM_UTF8 + raw, sources)
            with self.assertRaisesRegex(ValueError, 'differs'):
                verify_compiler_source(source, raw + b' ', sources)
            with self.assertRaisesRegex(ValueError, 'different project'):
                compiler_evidence(index, root / 'B.csproj')
            source.write_bytes(raw + b' ')
            with self.assertRaisesRegex(ValueError, 'fresh'):
                compiler_evidence(index, project)

    @unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                         importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
    def test_configured_catalog_and_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('namespace N;\n#if FEATURE\nclass A {}\n'
                                       '#else\nclass B {}\n#endif\n', encoding='utf-8')
            export = root / 'msbuild.json'
            properties = {'MSBuildProjectFullPath': str(project), 'DefineConstants': 'FEATURE'}
            export.write_text(json.dumps({'Properties': properties, 'Items': {'Compile': [{'Identity': 'A.cs'}]}}),
                              encoding='utf-8')
            result = type_catalog(project, export, configured=True)
            self.assertEqual([row['key'] for row in result['types']], ['N.A'])
            self.assertEqual(result['issues'], [])
            self.assertTrue(result['files'][0]['preprocessor_present'])
            self.assertFalse(result['configuration']['compiler_options_verified'])
            output = subprocess.check_output([sys.executable, str(Path(__file__).with_name('xanylizer.py')),
                                              'type-catalog', str(project), '--evaluated', str(export),
                                              '--configured'])
            self.assertEqual(json.loads(output)['types'], result['types'])
            del properties['DefineConstants']
            export.write_text(json.dumps({'Properties': properties, 'Items': {'Compile': []}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'DefineConstants'):
                type_catalog(project, export, configured=True)

    @unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                         importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
    def test_configured_type_uses_selects_active_base_list(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('namespace N;\nclass Base {}\n#if FEATURE\n'
                                       'class A : Base {}\n#else\nclass B : Missing {}\n#endif\n',
                                       encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project),
                                                         'DefineConstants': 'FEATURE'},
                                          'Items': {'Compile': [{'Identity': 'A.cs'}]}}), encoding='utf-8')
            result = type_uses(project, export, configured=True)
            self.assertEqual(result['issues'], [])
            self.assertEqual([(u['owner'], u['text'], u['candidates']) for u in result['uses']],
                             [('N.A', 'Base', ['N.Base'])])
            self.assertTrue(result['configuration']['define_constants'])


if __name__ == '__main__':
    unittest.main()
