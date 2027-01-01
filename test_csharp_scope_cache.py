import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from csharp_extension_binding import primitive_receiver
from csharp_receiver_binding import (ReceiverBindings, anonymous_shadows, anonymous_parent_shadows, static_scope, clear_scope_caches, enclosing_shadows,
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

    def test_anonymous_parent_scope_cache_copies_and_resets(self):
        raw = b'class A { static void M() { Call(p => p + p); } }'
        codec, tree = parse_source(raw)
        method = next(nodes(tree.root_node, 'method_declaration'))
        binary = next(nodes(tree.root_node, 'binary_expression'))
        left, right = binary.child_by_field_name('left'), binary.child_by_field_name('right')
        try:
            clear_scope_caches()
            with patch('csharp_receiver_binding.local_names', wraps=local_names) as lookup:
                first = anonymous_shadows(left, method, raw, codec)
                self.assertEqual(first, {'p'})
                first.add('mutated')
                self.assertEqual(anonymous_shadows(right, method, raw, codec), {'p'})
                self.assertEqual(lookup.call_count, 1)
            self.assertTrue(static_scope(method, raw, codec))
            self.assertTrue(static_scope(method, raw, codec))
            self.assertGreater(static_scope.cache_info().hits, 0)
            clear_scope_caches()
            self.assertEqual(static_scope.cache_info().currsize, 0)
            with patch('csharp_receiver_binding.local_names', wraps=local_names) as lookup:
                self.assertEqual(anonymous_shadows(left, method, raw, codec), {'p'})
                self.assertEqual(lookup.call_count, 1)
        finally:
            clear_scope_caches()

    def test_anonymous_parent_paths_match_original_walk(self):
        raw = b"""class C {
            System.Func<int,int> Field = fieldValue => fieldValue;
            int Property => Call(propValue => propValue);
            void Run((int,int)[] pairs) {
                Call(outer => {
                    int local = outer;
                    Call(inner => local + inner);
                    Call(delegate(int parameter) { return parameter + local; });
                    int Local(int input) => Call(nested => nested + input + local);
                    var query = from row in pairs where row.Item1 > 0 select Call(item => item + local);
                    return local;
                });
                Call(opaque => {
                    foreach(var (one, two) in pairs) Call(x => x + one + two);
                    return opaque;
                });
                Call(ordinary => ordinary);
                var outside = 1;
            }
            void Other() { Call(x => x); }
        }"""
        codec, tree = parse_source(raw)
        def original(node, method, data=raw):
            names, current = set(), node.parent
            while current and current != method:
                if current.type in ('lambda_expression', 'anonymous_method_expression'):
                    scoped = local_names(current, data, codec)
                    if scoped is None:
                        return None
                    names.update(scoped)
                current = current.parent
            return names

        scopes, pending, all_nodes = [], [tree.root_node], []
        while pending:
            node = pending.pop()
            all_nodes.append(node)
            if node.type in ('method_declaration', 'property_declaration', 'variable_declarator',
                             'lambda_expression', 'anonymous_method_expression', 'local_function_statement'):
                scopes.append(node)
            pending.extend(reversed(node.named_children))
        try:
            # Include nonancestor contexts and context equal to the node: the
            # original walk uses actual ancestry, not merely syntax spans.
            comparisons = [(node, scope) for node in all_nodes for scope in scopes]
            expected = [original(node, scope) for node, scope in comparisons]
            self.assertIn(None, expected)
            self.assertTrue(any(value for value in expected))
            for _ in range(2):
                self.assertEqual([anonymous_shadows(node, scope, raw, codec) for node, scope in comparisons], expected)
            for (node, scope), wanted in zip(comparisons, expected):
                found = anonymous_shadows(node, scope, raw, codec)
                if found is not None:
                    found.add('not_a_declaration')
                    self.assertEqual(anonymous_shadows(node, scope, raw, codec), wanted)
            # The key preserves raw and syntax identity even when offsets
            # stay unchanged; no result crosses a file/tree reset.
            renamed = raw.replace(b'ordinary', b'changed_')
            changed = [original(node, scope, renamed) for node, scope in comparisons]
            self.assertNotEqual(changed, expected)
            self.assertEqual([anonymous_shadows(node, scope, renamed, codec) for node, scope in comparisons], changed)
            _, other_tree = parse_source(renamed)
            bindings = ReceiverBindings([])
            bindings.aliases(other_tree, renamed, codec)
            self.assertEqual([anonymous_shadows(node, scope, raw, codec) for node, scope in comparisons], expected)
        finally:
            clear_scope_caches()

    def test_block_declarations_preserve_order_and_scope(self):
        raw = b'class A { void M() { int @first = 1, second = 2; { string first = ""; first.ToString(); } second.ToString(); } }'
        codec, tree = parse_source(raw)
        method = next(nodes(tree.root_node, 'method_declaration'))
        bindings = ReceiverBindings([])
        bindings.aliases(tree, raw, codec)
        receivers = [n.child_by_field_name('expression') for n in nodes(tree.root_node, 'member_access_expression')]
        self.assertEqual(primitive_receiver(receivers[0], method, 'A', raw, codec, bindings), 'string')
        self.assertEqual(primitive_receiver(receivers[1], method, 'A', raw, codec, bindings), 'int')
        block = next(nodes(tree.root_node, 'block'))
        self.assertEqual(set(bindings.local_declarations(block, raw, codec)), {'first', 'second'})
        self.assertIs(bindings.local_declarations(block, raw, codec), bindings.local_declarations(block, raw, codec))

    def test_pattern_guard_cache_preserves_positions_labels_and_file_reset(self):
        raw = b"""class A {
            void M(object value) {
                target.Touch();
                if (!(value is Item target)) return;
                target.Touch();
                barrier: target.Touch();
                target.Touch();
                if (!(value is Item second)) { value.ToString(); }
                second.Touch();
            }
        }"""
        codec, tree = parse_source(raw)
        method = next(nodes(tree.root_node, 'method_declaration'))
        bindings = ReceiverBindings(['A','Item'])
        bindings.aliases(tree, raw, codec)
        receivers = [n.child_by_field_name('expression')
                     for n in nodes(method, 'member_access_expression')
                     if raw[n.start_byte:n.end_byte].endswith(b'.Touch')]
        def results():
            return [bool(bindings.positive_pattern_kind(n, method, raw, codec)) for n in receivers]
        self.assertEqual(results(), [False, True, False, False, False])
        self.assertEqual(len(bindings.block_pattern_guards), 1)
        guards = next(iter(bindings.block_pattern_guards.values()))
        self.assertEqual([n.type for n in guards], ['labeled_statement', 'if_statement'])
        self.assertEqual(results(), [False, True, False, False, False])
        self.assertIs(guards, next(iter(bindings.block_pattern_guards.values())))
        other = b'class B { void N() {} }'
        other_codec, other_tree = parse_source(other)
        bindings.aliases(other_tree, other, other_codec)
        self.assertFalse(bindings.block_pattern_guards)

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
