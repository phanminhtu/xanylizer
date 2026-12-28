import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from analyze_cpp import analyze, compiler_args, cross_target, include_search, normalize_toolchain, select_target, discover_libclang, source_language, probe_compiler, diagnostic_details, fast16_compat_args, parse_assembly_evidence, cache_read, cache_write, file_digest

class CppIndexTests(unittest.TestCase):
    def setUp(self):
        # Keep benchmark settings from leaking into synthetic test projects.
        environment = patch.dict(os.environ, {
            'XANYLIZER_CPP_CACHE': '0',
            'XANYLIZER_CPP_CACHE_TU': '0',
            'XANYLIZER_CPP_CACHE_WHOLE': '0',
            'XANYLIZER_CPP_CACHE_DIR': '',
            'XANYLIZER_LIBCLANG': '',
            'XANYLIZER_WORKERS': '1',
        })
        environment.start()
        self.addCleanup(environment.stop)
        # Cache semantics tests must not depend on free space on the host.
        # Actual writes still happen in disposable temporary directories.
        from collections import namedtuple
        usage = namedtuple('Usage', 'total used free')
        disk = patch('analyze_cpp.shutil.disk_usage',
                     return_value=usage(1024**3, 0, 1024**3))
        disk.start()
        self.addCleanup(disk.stop)

    def test_symbols_and_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'main.cpp'
            source.write_text('struct Lamp { void on() {} }; int main() { Lamp x; x.on(); }\n')
            database = root / 'compile_commands.json'
            database.write_text(json.dumps([dict(directory=str(root), file=str(source),
                arguments=['clang++', '-std=c++17', '-c', str(source), '-o', 'main.o'])]))
            result = analyze(database)
            self.assertEqual(result['Diagnostics'], [])
            names = [s['Name'] for s in result['Symbols']]
            self.assertIn('Lamp', names)
            self.assertTrue(any(n.startswith('Lamp.on(') for n in names))
            self.assertTrue(any(r[5] == 4 and names[r[0]].startswith('Lamp.on(')
                                for r in result['References']))

    def test_parallel_matches_serial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'common.h').write_text('inline int shared() { return 1; }\n')
            entries = []
            for i in range(8):
                source = root / f'file{i}.cpp'
                source.write_text(f'#include "common.h"\nint f{i}() {{ return shared(); }}\n')
                entries.append(dict(directory=str(root), file=str(source),
                    arguments=['clang++', '-std=c++17', '-c', str(source)]))
            database = root / 'compile_commands.json'
            database.write_text(json.dumps(entries))
            serial = analyze(database, workers=1)
            parallel = analyze(database, workers=2)
            self.assertEqual(serial, parallel)
            self.assertEqual(serial['Diagnostics'], [])
            self.assertEqual(sum(s['Name'] == 'shared()' for s in serial['Symbols']), 1)

    def test_unsupported_target(self):
        with patch('analyze_cpp.supports_target', return_value=False):
            target, warnings = select_target('xtensa-esp32s3-elf')
            self.assertIsNone(target)
            self.assertTrue(warnings)

    def test_explicit_library(self):
        with patch.dict(os.environ, {'XANYLIZER_LIBCLANG': 'custom.dll'}):
            self.assertEqual(discover_libclang(['xtensa-esp32s3-elf']), 'custom.dll')

    def test_cross_target(self):
        self.assertEqual(cross_target('xtensa-esp32s3-elf-g++.exe'), 'xtensa-esp32s3-elf')
        self.assertEqual(cross_target('riscv32-esp-elf-gcc'), 'riscv32-none-elf')
        self.assertEqual(cross_target('arm-none-eabi-g++'), 'arm-none-eabi')
        self.assertIsNone(cross_target('clang++'))

    def test_include_search(self):
        output = 'ignored\n#include <...> search starts here:\n /gcc/include\n /target/include\nEnd of search list.\n'
        self.assertEqual(include_search(output), ['/gcc/include', '/target/include'])

    def test_fast16_compatibility(self):
        macros = {'__INT_FAST16_TYPE__': 'int', '__UINT_FAST16_TYPE__': 'unsigned int'}
        self.assertEqual(fast16_compat_args('xtensa-esp32s3-elf', macros, []),
            ['-U__INT_FAST16_TYPE__', '-D__INT_FAST16_TYPE__=int',
             '-U__UINT_FAST16_TYPE__', '-D__UINT_FAST16_TYPE__=unsigned int'])
        self.assertEqual(fast16_compat_args('arm-none-eabi', macros, []), [])
        self.assertEqual(fast16_compat_args('xtensa-esp32s3-elf', macros, ['-D', '__INT_FAST16_TYPE__=short']), [])

    def test_nested_diagnostics(self):
        from types import SimpleNamespace
        class Note:
            def __init__(self, message, children=()):
                self.message = message
                self.children = children
            def __str__(self):
                return self.message
        self.assertEqual(diagnostic_details(Note('error', [Note('candidate note')])),
                         ['error', 'candidate note'])

    def test_compiler_probe(self):
        from subprocess import CompletedProcess
        probe_compiler.cache_clear()
        with patch('analyze_cpp.subprocess.run', return_value=CompletedProcess([], 0,
                '#define __UINT_FAST16_TYPE__ unsigned int\n#define __GNUC__ 8\n',
                '#include <...> search starts here:\n /gcc/include\nEnd of search list.\n')) as run:
            paths, macros = probe_compiler('gcc', str(Path.cwd()), 'c++', ('-std=gnu++11',))
            self.assertEqual(len(paths), 1)
            self.assertEqual(macros['__UINT_FAST16_TYPE__'], 'unsigned int')
            self.assertIn('-dM', run.call_args.args[0])
            probe_compiler('gcc', str(Path.cwd()), 'c++', ('-std=gnu++11',))
            self.assertEqual(run.call_count, 1)
        probe_compiler.cache_clear()

    def test_source_language(self):
        self.assertEqual(source_language(dict(arguments=['gcc', '-x', 'assembler-with-cpp']), Path('test.cpp')), 'assembler-with-cpp')
        self.assertEqual(source_language(dict(arguments=['gcc']), Path('test.S')), 'assembler-with-cpp')
        self.assertEqual(source_language(dict(arguments=['g++']), Path('sketch.ino.cpp')), 'c++')

    def test_cache_multiple_batches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / '.git').mkdir()
            entries = []
            for i in range(8):
                source = root / f'file{i}.cpp'
                source.write_text(f'int f{i}() {{ return {i}; }}')
                entries.append(dict(directory=str(root), file=str(source),
                                    arguments=['clang++', str(source)]))
            database = root / 'compile_commands.json'
            database.write_text(json.dumps(entries))
            with patch.dict(os.environ, {'XANYLIZER_CPP_CACHE': '1', 'XANYLIZER_CPP_CACHE_TU': '0', 'XANYLIZER_LIBCLANG': ''}), \
                 patch('analyze_cpp.cache_namespace', return_value='test'), \
                 patch('analyze_cpp.batch_cache_key', side_effect=lambda task, ns: str(task[1][0][0])):
                cold = analyze(database, workers=1)
                self.assertEqual(len(list((root / '.git' / 'xanylizer-cache' / 'cpp').glob('*.json.gz'))), 2)
                with patch('analyze_cpp.analyze_batch', side_effect=AssertionError('Unexpected cache miss')):
                    warm = analyze(database, workers=1)
                self.assertEqual(cold, warm)

    def test_per_tu_cache_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / '.git').mkdir()
            entries = []
            for i in range(5):
                source = root / f'file{i}.cpp'
                source.write_text(f'int f{i}() {{ return {i}; }}')
                entries.append(dict(directory=str(root), file=str(source),
                                    arguments=['clang++', str(source)]))
            database = root / 'compile_commands.json'
            database.write_text(json.dumps(entries))
            with patch.dict(os.environ, {'XANYLIZER_CPP_CACHE': '1',
                                        'XANYLIZER_CPP_CACHE_TU': '1',
                                        'XANYLIZER_LIBCLANG': ''}), \
                 patch('analyze_cpp.cache_namespace', return_value='test'), \
                 patch('analyze_cpp.batch_cache_key', side_effect=lambda task, ns: str(task[1][0][0])):
                analyze(database, workers=1)
                (root / 'file2.cpp').write_text('int changed() { return 22; }')
                from analyze_cpp import analyze_batch
                with patch('analyze_cpp.analyze_batch', wraps=analyze_batch) as run:
                    result = analyze(database, workers=1)
                    self.assertEqual(run.call_count, 1)
                    self.assertTrue(any(s['Name'] == 'changed()' for s in result['Symbols']))
                    self.assertFalse(any(s['Name'] == 'f2()' for s in result['Symbols']))

    def test_include_topology_invalidation(self):
        from analyze_cpp import directory_topology, include_roots
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nested = root / 'include'
            nested.mkdir()
            header = nested / 'a.h'
            header.write_text('one')
            directory_topology.cache_clear()
            before = directory_topology(str(root))
            header.write_text('two')
            directory_topology.cache_clear()
            self.assertEqual(before, directory_topology(str(root)))
            (nested / 'shadow.h').write_text('new')
            directory_topology.cache_clear()
            self.assertNotEqual(before, directory_topology(str(root)))
            self.assertIn(str(nested.resolve()), include_roots(['-Iinclude'], root, root / 'a.cpp'))

    def test_cache_cleanup(self):
        import time
        from analyze_cpp import prune_cache
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            active = root / ('a' * 64 + '.json.gz')
            obsolete = root / ('b' * 64 + '.json.gz')
            recent = root / ('c' * 64 + '.json.gz')
            unrelated = root / 'notes.txt'
            for path in (active, obsolete, recent, unrelated):
                path.write_bytes(b'123')
            now = time.time()
            for path in (active, obsolete, unrelated):
                os.utime(path, (now - 7200, now - 7200))
            self.assertEqual(prune_cache(root, {active}, now), (1, 3))
            self.assertTrue(active.exists())
            self.assertTrue(recent.exists())
            self.assertTrue(unrelated.exists())
            self.assertFalse(obsolete.exists())

    def test_merge_symbol_coordinates(self):
        from analyze_cpp import merge_symbol, finalize_symbols
        first = dict(Declarations=[[0, 7, 2], [0, 3, 1]],
                     SourceSpans=[[0, 7, 2, 8, 1]],
                     ContainingMember=1, Base='A', Interfaces=['B'], Name='first')
        second = dict(Declarations=[[0, 3, 1], [1, 9, 2]],
                      SourceSpans=[[0, 7, 2, 8, 1], [1, 9, 2, 10, 1]],
                      ContainingMember=-1, Base='B', Interfaces=['C'], Name='second')
        record = merge_symbol(None, first, [2], [5, 6])
        record = merge_symbol(record, second, [2, 1], [5])
        finalize_symbols([record])
        self.assertEqual(record['Declarations'], [[1, 9, 2], [2, 3, 1], [2, 7, 2]])
        self.assertEqual(record['SourceSpans'], [[1, 9, 2, 10, 1], [2, 7, 2, 8, 1]])
        self.assertEqual(record['ContainingMember'], 6)
        self.assertEqual(record['Base'], 'A')
        self.assertEqual(record['Interfaces'], ['B', 'C'])
        self.assertEqual(record['Name'], 'first')

    def test_resolved_include_memoization(self):
        from analyze_cpp import resolved_include, include_roots
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            resolved_include.cache_clear()
            expected = str((root / 'include').resolve())
            for i in range(5):
                self.assertIn(expected, include_roots(['-Iinclude', '-isystem', 'include'], root, root / 'a.cpp'))
            self.assertEqual(resolved_include.cache_info().misses, 1)
            self.assertEqual(resolved_include.cache_info().hits, 9)
            resolved_include.cache_clear()

    def test_cache_json_codec_interoperability(self):
        import analyze_cpp as cpp
        if cpp.orjson is None:
            self.skipTest('Optional orjson not installed')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.cpp'
            source.write_text('int a;')
            deps = {str(source): file_digest(source)}
            path = root / 'cache.json.gz'
            result = ([('fallback', 'a.cpp', 1, 1)], [], [], set(), {}, [], 1, 0, 0, 1.0, 2.0)
            cache_write(path, result, deps)
            fast = cache_read(path)
            with patch('analyze_cpp.orjson', None):
                self.assertEqual(cache_read(path), fast)
                cache_write(path, result, deps)
            self.assertEqual(cache_read(path), fast)

    def test_whole_cache_end_to_end_invalidation(self):
        import analyze_cpp as cpp
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / '.git').mkdir()
            header = root / 'common.h'
            header.write_text('inline int shared() { return 1; }\n')
            a, b = root / 'a.cpp', root / 'b.cpp'
            a.write_text('#include "common.h"\nint a() { return shared(); }\n')
            b.write_text('#include "common.h"\n#ifdef FEATURE\nint feature() { return shared(); }\n#else\nint b() { return shared(); }\n#endif\n')
            entries = [dict(directory=str(root), file=str(source),
                            arguments=['clang++', '-std=c++17', '-c', str(source)])
                       for source in (a, b)]
            database = root / 'compile_commands.json'

            def save_commands():
                database.write_text(json.dumps(entries))

            def check(expected_parses):
                with patch('analyze_cpp.analyze_batch', wraps=cpp.analyze_batch) as run:
                    actual = analyze(database, workers=1)
                    self.assertEqual(run.call_count, expected_parses)
                with patch('analyze_cpp.cache_namespace', return_value=None):
                    expected = analyze(database, workers=1)
                # Cache mode adds a diagnostic and changes the analysis level.
                for key in ('Files', 'Symbols', 'References', 'Fingerprint', 'Engine'):
                    self.assertEqual(actual[key], expected[key], key)
                return actual

            save_commands()
            with patch.dict(os.environ, {'XANYLIZER_CPP_CACHE': '1',
                                        'XANYLIZER_CPP_CACHE_TU': '1',
                                        'XANYLIZER_CPP_CACHE_WHOLE': '1',
                                        'XANYLIZER_CPP_CACHE_DIR': '',
                                        'XANYLIZER_LIBCLANG': ''}), \
                 patch('analyze_cpp.cache_namespace', return_value='integration-test'), \
                 patch('analyze_cpp.resolved_compiler', return_value=Path(__file__).resolve()):
                # Real batch keys, dependency hashing, cache I/O and AST parsing.
                check(2)
                with patch('analyze_cpp.cache_read', side_effect=AssertionError('Whole cache did not hit')):
                    check(0)
                a.write_text('#include "common.h"\nint changed() { return shared(); }\n')
                changed = check(1)
                self.assertTrue(any(s['Name'] == 'changed()' for s in changed['Symbols']))
                with patch('analyze_cpp.cache_read', side_effect=AssertionError('Whole cache did not hit')):
                    check(0)
                header.write_text('inline int replacement() { return 2; }\ninline int shared() { return replacement(); }\n')
                changed = check(2)
                self.assertTrue(any(s['Name'] == 'replacement()' for s in changed['Symbols']))
                entries[1]['arguments'].insert(1, '-DFEATURE=1')
                save_commands()
                changed = check(1)
                self.assertTrue(any(s['Name'] == 'feature()' for s in changed['Symbols']))
                self.assertFalse(any(s['Name'] == 'b()' for s in changed['Symbols']))
                with patch('analyze_cpp.cache_read', side_effect=AssertionError('Whole cache did not hit')):
                    check(0)

    def test_whole_cache_dependency_invalidation(self):
        import os
        from analyze_cpp import whole_cache_read, whole_cache_write
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'a.cpp'
            source.write_text('int a;')
            path = root / 'whole.json.gz'
            result = dict(Engine='LibClang', Symbols=[dict(Name='a')], References=[(1, 2, 3)])
            whole_cache_write(path, result, {str(source): file_digest(source)})
            self.assertEqual(whole_cache_read(path), result)
            previous = source.stat()
            source.write_text('int b;')
            os.utime(source, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            self.assertIsNone(whole_cache_read(path))

    def test_cache_dependency_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            header = root / 'header.h'
            header.write_text('first')
            path = root / 'cache.json.gz'
            result = ([('fallback', 'a.cpp', 1, 1)], [], [], set(), {}, [], 1, 0, 0, 1.0, 2.0)
            cache_write(path, result, {str(header): file_digest(header)})
            timings = dict(gzip=0.0, json=0.0, dependencies=0.0)
            hit = cache_read(path, timings)
            self.assertTrue(all(value >= 0 for value in timings.values()))
            self.assertEqual(hit[0], result[0])
            self.assertEqual(hit[9:11], [0.0, 0.0])
            header.write_text('changed')
            self.assertIsNone(cache_read(path))

    def test_assembly_evidence(self):
        result = parse_assembly_evidence('# 1 "test.S"\n.global entry\nentry:\n call4 handler\n1:\n j 1b\n')
        self.assertEqual(result, dict(labels=['entry'], exports=['entry'], direct_calls=['handler']))

    def test_assembly_source_provenance(self):
        root = Path.cwd()
        source = root / 'test.S'
        text = '# 1 "test.S"\n.global entry\n# 1 "sdk.h" 1\nsdk_label:\n call4 sdk_handler\n# 7 "test.S" 2\nentry:\n call4 handler\n'
        self.assertEqual(parse_assembly_evidence(text, source, root),
                         dict(labels=['entry'], exports=['entry'], direct_calls=['handler']))

    def test_assembly_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'main.cpp'
            asm = root / 'code.s'
            source.write_text('int main() { return 0; }')
            asm.write_text('.text')
            database = root / 'compile_commands.json'
            database.write_text(json.dumps([
                dict(directory=str(root), file=str(source), arguments=['clang++', str(source)]),
                dict(directory=str(root), file=str(asm), arguments=['clang', '-x', 'assembler', str(asm)])]))
            result = analyze(database, workers=1)
            self.assertEqual(result['AnalysisLevel'], 'PartialCompilerIndex')
            self.assertTrue(any('Assembly TU excluded' in d for d in result['Diagnostics']))
            self.assertTrue(any(s['Name'] == 'main()' for s in result['Symbols']))

    def test_compiler_arguments(self):
        root = Path.cwd()
        source = root / 'test.cpp'
        entry = dict(arguments=['g++', '-Iinclude', '-DTEST=1', '-c', str(source), '-o', 'a.o', '-MMD'])
        self.assertEqual(compiler_args(entry, source, root), ['-Iinclude', '-DTEST=1'])

if __name__ == '__main__':
    unittest.main()
