import codecs
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from csharp_type_uses import source_type_uses, type_uses


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class TypeUsesTests(unittest.TestCase):
    def test_namespace_alias_qualifier(self):
        raw = b'''using Ns = global::N;
using T = global::N.Base;
namespace N { class Base {} class Box<T> {} }
class C : Ns::Base { Ns::Box<int> field; T::Nested invalid; }
'''
        uses = source_type_uses(raw, {'N.Base', 'N.Box`1', 'C'}, aliases=True)['uses']
        self.assertEqual([u.get('alias_hint', {}).get('candidates') for u in uses],
                         [['N.Base'], ['N.Box`1'], None])
        self.assertTrue(all(not u['candidates'] for u in uses))
        self.assertFalse(any(u['text'].startswith('Ns::') for u in
                             source_type_uses(raw, {'N.Base', 'C'})['uses']))

    def test_direct_lexical_scopes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('''namespace Outer {
class Base {}
namespace Inner {
class Base {}
class C { class Nested {} Base a; Nested b; }
class Generic<Base> { Base value; }
}
}''', encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            uses = type_uses(project, export, scopes=True)['uses']
            self.assertEqual(uses[0]['scope_hints'],
                             [{'scope': 'Outer.Inner', 'candidates': ['Outer.Inner.Base']},
                              {'scope': 'Outer', 'candidates': ['Outer.Base']}])
            self.assertEqual(uses[1]['scope_hints'],
                             [{'scope': 'Outer.Inner.C', 'candidates': ['Outer.Inner.C+Nested']}])
            self.assertEqual(uses[2]['scope_hints'], [])

    def test_file_local_alias_hints_respect_namespace_scopes(self):
        raw = b'''using P = global::N.Base;
namespace N { class Base {} class Other {} }
namespace X { using P = global::N.Other; class C : P {} }
namespace Y { class D : P {} }
namespace Z { class C<P> { P value; } }
'''
        uses = source_type_uses(raw, {'N.Base', 'N.Other', 'X.C', 'Y.D', 'Z.C`1'}, aliases=True)['uses']
        self.assertEqual([u['alias_hint']['candidates'] for u in uses if 'alias_hint' in u],
                         [['N.Other'], ['N.Base']])
        self.assertNotIn('alias_hint', uses[-1])
        self.assertFalse(any('alias_hint' in u for u in source_type_uses(raw, {'N.Base'})['uses']))

    def test_alias_hints_skip_unsupported_and_shadowed_targets(self):
        raw = b'''using P = N.Base;
using Q = global::N.Base;
namespace N { class Base {} }
class C<Q> { P a; Q b; }
'''
        uses = source_type_uses(raw, {'N.Base', 'C`1'}, aliases=True)['uses']
        self.assertFalse(any('alias_hint' in u for u in uses))

    def test_explicit_names_and_type_contexts(self):
        source = b'''using global::N;
class A : global::N.Base<int> {
    global::N.Outer<int>.Inner<string> field;
    global::N.C M(global::N.C x) => new global::N.C();
    Other::N.C ignored;
    void F() { global::N.C.Static(); }
    global::Missing.T missing;
}'''
        result = source_type_uses(source, {'N.Base`1', 'N.Outer`1+Inner`1', 'N.C'})
        self.assertFalse(result['semantic'])
        self.assertEqual([u['candidates'] for u in result['uses']],
                         [['N.Base`1'], ['N.Outer`1+Inner`1'], ['N.C'], ['N.C'], ['N.C'], []])
        self.assertEqual([source[u['start_byte']:u['end_byte']].decode() for u in result['uses']],
                         ['Base', 'Inner', 'C', 'C', 'C', 'T'])

    def test_encoding_and_nested_generic_arguments(self):
        source = 'class A { global::N.Box<global::N.T> x; }'
        for codec, bom in [('utf-8', codecs.BOM_UTF8), ('utf-16-le', codecs.BOM_UTF16_LE),
                           ('utf-16-be', codecs.BOM_UTF16_BE)]:
            with self.subTest(codec=codec):
                raw = bom + source.encode(codec)
                result = source_type_uses(raw, {'N.Box`1', 'N.T'})
                self.assertEqual([u['candidates'] for u in result['uses']], [['N.Box`1'], ['N.T']])
                self.assertEqual(raw[result['uses'][0]['start_byte']:result['uses'][0]['end_byte']].decode(codec),
                                 'Box')

    def test_unqualified_names_return_all_candidates(self):
        raw = b'namespace N; class A { C a; Box<int> b; Unknown c; N.C d; }'
        result = source_type_uses(raw, {'N.C', 'Other.C', 'N.Box`1'})
        self.assertEqual([u['candidates'] for u in result['uses']],
                         [['N.C', 'Other.C'], ['N.Box`1'], [], ['N.C']])
        self.assertTrue(all(not u['global_qualified'] for u in result['uses']))

    def test_project_catalog_and_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('namespace N; class C {} class A { global::N.C field; }',
                                      encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            result = type_uses(project, export, file='a.cs')
            self.assertEqual(result['uses'][0]['candidates'], ['N.C'])
            self.assertEqual(type_uses(project, export, file='missing.cs')['issues'][0]['reason'],
                             'not_in_compile_catalog')
            with self.assertRaisesRegex(ValueError, 'outside'):
                type_uses(project, export, file='../outside.cs')
            output = subprocess.check_output([sys.executable, str(Path(__file__).with_name('xanylizer.py')),
                                              'type-uses', str(project), '--evaluated', str(export)])
            self.assertEqual(json.loads(output)['total'], 1)

    def test_base_candidates_keep_declaring_type(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('namespace N; class Base<T> {} class A : Base<C> {} class C {}',
                                      encoding='utf-8')
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project)},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}]}}), encoding='utf-8')
            rows = type_uses(project, export)['uses']
            self.assertEqual([(r['role'], r['owner'], r['candidates']) for r in rows],
                             [('base', 'N.A', ['N.Base`1']), ('type_argument', 'N.A', ['N.C'])])
            output = subprocess.check_output([sys.executable, str(Path(__file__).with_name('xanylizer.py')),
                                              'type-uses', str(project), '--evaluated', str(export), '--bases'])
            self.assertEqual(json.loads(output)['total'], 1)


if __name__ == '__main__':
    unittest.main()
