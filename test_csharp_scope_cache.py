import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from csharp_extension_binding import primitive_receiver
from csharp_receiver_binding import (ReceiverBindings, clear_scope_caches, enclosing_shadows,
                                     local_names, possible_shadows)
from csharp_scalar_binding import scalar_arguments
from csharp_syntax import analyze, parse_source
from csharp_syntax_index import build_index
from csharp_preprocessor import preprocess


def nodes(root, kind):
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type == kind:
            yield node
        pending.extend(reversed(node.named_children))


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class ScopeCacheTests(unittest.TestCase):
    def test_scope_results_are_independent(self):
        raw = b'class A { void M(int p) { int x = 1; void Local() { int y = 2; } } }'
        _, tree = parse_source(raw)
        method, local = list(nodes(tree.root_node, 'method_declaration'))[0], next(
            nodes(tree.root_node, 'local_function_statement'))
        try:
            for function, scope in ((local_names, method), (possible_shadows, method),
                                    (enclosing_shadows, local)):
                expected = function(scope, raw, 'utf-8')
                result = function(scope, raw, 'utf-8')
                result.add('modified')
                self.assertEqual(function(scope, raw, 'utf-8'), expected)
            self.assertEqual(analyze(raw), analyze(raw, ('utf-8', tree)))
        finally:
            clear_scope_caches()

    def test_block_declarations_preserve_order_and_scope(self):
        raw = b'class A { void M() { int @first = 1, second = 2; { string first = ""; first.ToString(); } second.ToString(); } }'
        codec, tree = parse_source(raw)
        method = next(nodes(tree.root_node, 'method_declaration'))
        bindings = ReceiverBindings([])
        bindings.aliases(tree, raw, codec)
        receivers = [n.child_by_field_name('expression') for n in nodes(tree.root_node, 'member_access_expression')]
        self.assertEqual(primitive_receiver(receivers[0], method, 'A', raw, codec, {}, bindings), 'string')
        self.assertIsNone(primitive_receiver(receivers[1], method, 'A', raw, codec, {}, bindings))
        block = next(nodes(tree.root_node, 'block'))
        self.assertEqual(set(bindings.local_declarations(block, raw, codec)), {'first', 'second'})
        self.assertIs(bindings.local_declarations(block, raw, codec), bindings.local_declarations(block, raw, codec))

    def test_scalar_arguments_reuse_block_declarations(self):
        raw = b'class A { void M(int p) { int x = 1, y = 2; F(x, y, p); F(x); { string x = ""; F(x); } } }'
        codec, tree = parse_source(raw)
        method = next(nodes(tree.root_node, 'method_declaration'))
        calls = list(nodes(tree.root_node, 'invocation_expression'))
        bindings = ReceiverBindings(())
        bindings.aliases(tree, raw, codec)
        self.assertEqual([scalar_arguments(call, method, raw, codec, bindings) for call in calls],
                         [['int', 'int', 'int'], ['int'], ['string']])
        self.assertEqual(len(bindings.block_locals), 2)

    def test_index_projects_each_source_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'a.cs').write_text('global using N; namespace N { class A { public void M() {} } }',
                                      encoding='utf-8')
            (root / 'b.cs').write_text('class B { void M(A a) { a.M(); } }', encoding='utf-8')
            for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c',
                          'user.email=test@example.invalid', 'commit', '-qm', 'fixture']):
                subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            export = root / 'msbuild.json'
            export.write_text(json.dumps({'Properties': {'MSBuildProjectFullPath': str(project), 'DefineConstants': ''},
                                          'Items': {'Compile': [{'Identity': 'a.cs'}, {'Identity': 'b.cs'}]}}),
                              encoding='utf-8')
            with patch('csharp_type_catalog.preprocess', wraps=preprocess) as project_source:
                build_index(project, export)
            self.assertEqual(project_source.call_count, 2)


if __name__ == '__main__':
    unittest.main()
