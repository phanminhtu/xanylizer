"""Compiler-backed C/C++ index using the existing StarAnalyzer interchange schema."""
import hashlib
import gzip
import tempfile
import json
import os
import shlex
import shutil
import subprocess
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path
from importlib.metadata import version, PackageNotFoundError

from clang import cindex

try:
    import orjson
except ImportError:
    orjson = None

_dll_handles = []

def configure_libclang(library=None):
    if library:
        path = Path(library).resolve()
        if not path.is_file():
            raise RuntimeError('LibClang DLL not found: ' + str(path))
        if os.name == 'nt':
            _dll_handles.append(os.add_dll_directory(str(path.parent)))
        cindex.Config.set_library_file(str(path))

def discover_libclang(targets):
    explicit = os.environ.get('STARANALYZER_LIBCLANG')
    if explicit:
        return explicit
    if not any(t.startswith('xtensa-') for t in targets):
        return None
    roots = []
    esp = os.environ.get('ESP_CLANG_LIBS_PATH')
    if esp:
        roots.append(Path(esp))
    roots.extend([Path.home() / '.staranalyzer' / 'esp-clang',
                  Path.home() / '.espressif' / 'tools' / 'esp-clang-libs'])
    for root in roots:
        if root.is_file():
            return str(root.resolve())
        if root.is_dir():
            candidates = sorted((p for p in root.rglob('*.dll')
                if re.fullmatch(r'libclang(?:-\d+)?\.dll', p.name, re.I)),
                key=lambda p: str(p), reverse=True)
            if candidates:
                return str(candidates[0].resolve())
    return None

def initialize_worker(library):
    configure_libclang(library)

TYPES = {'STRUCT_DECL': 'Struct', 'CLASS_DECL': 'Class', 'UNION_DECL': 'Struct',
         'ENUM_DECL': 'Enum', 'CLASS_TEMPLATE': 'Class',
         'CLASS_TEMPLATE_PARTIAL_SPECIALIZATION': 'Class'}
METHODS = {'FUNCTION_DECL', 'CXX_METHOD', 'CONSTRUCTOR', 'DESTRUCTOR',
           'FUNCTION_TEMPLATE', 'CONVERSION_FUNCTION'}
KINDS = {'FIELD_DECL': 'Field', 'VAR_DECL': 'Field', 'PARM_DECL': 'Parameter',
         'ENUM_CONSTANT_DECL': 'Field', 'TYPEDEF_DECL': 'NamedType',
         'TYPE_ALIAS_DECL': 'NamedType', 'MACRO_DEFINITION': 'Macro'}
REFS = {'DECL_REF_EXPR', 'MEMBER_REF_EXPR', 'TYPE_REF', 'TEMPLATE_REF',
        'NAMESPACE_REF', 'OVERLOADED_DECL_REF', 'MACRO_INSTANTIATION',
        'CALL_EXPR', 'CXX_BASE_SPECIFIER'}

def command_args(entry):
    if 'arguments' in entry:
        args = entry['arguments']
    elif os.name == 'nt':
        import ctypes
        count = ctypes.c_int()
        split = ctypes.windll.shell32.CommandLineToArgvW
        split.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
        split.restype = ctypes.POINTER(ctypes.c_wchar_p)
        ptr = split(entry['command'], ctypes.byref(count))
        if not ptr:
            raise ValueError('Cannot split Windows compilation command')
        try:
            args = [ptr[i] for i in range(count.value)]
        finally:
            ctypes.windll.kernel32.LocalFree(ctypes.cast(ptr, ctypes.c_void_p))
    else:
        args = shlex.split(entry['command'])
    return args

def source_language(entry, source):
    args = command_args(entry)
    language = None
    for i, arg in enumerate(args):
        if arg == '-x' and i + 1 < len(args):
            language = args[i + 1]
        elif arg.startswith('-x') and len(arg) > 2:
            language = arg[2:]
    if language and language != 'none':
        return language
    if source.suffix.lower() in ('.s', '.asm'):
        return 'assembler-with-cpp' if source.suffix == '.S' else 'assembler'
    return 'c' if source.suffix == '.c' else 'c++'

def compiler_args(entry, source, directory):
    args = command_args(entry)
    result = []
    iterator = iter(args[1:])
    for arg in iterator:
        if arg in ('-o', '-MF', '-MT', '-MQ', '-MJ'):
            next(iterator, None)
        elif arg in ('-c', '-MMD', '-MD', '-MP', '-MM', '-M'):
            continue
        elif arg.startswith(('-MF', '-MT', '-MQ', '-MJ', '-o')) and not arg.startswith('-objc'):
            continue
        elif not arg.startswith('-') and (directory / arg).resolve() == source:
            continue
        else:
            result.append(arg)
    return result

# GCC options with no direct Clang frontend equivalent.
GCC_ONLY = frozenset(('-free', '-fipa-pta', '-fno-tree-switch-conversion',
                      '-fstrict-volatile-bitfields', '-freorder-blocks', '-mlongcalls',
                      '-fsingle-precision-constant'))

def cross_target(executable):
    name = Path(executable).name.lower()
    match = re.fullmatch(r'(xtensa-[a-z0-9_-]+-elf|riscv(?:32|64)-[a-z0-9_-]*elf|arm-none-eabi)-(?:gcc|g\+\+)(?:\.exe)?', name)
    if not match:
        return None
    triple = match.group(1)
    if triple.startswith('xtensa-'):
        return triple
    if triple.startswith('riscv32-'):
        return 'riscv32-none-elf'
    if triple.startswith('riscv64-'):
        return 'riscv64-none-elf'
    return triple

def include_search(output):
    paths = []
    active = False
    for line in output.splitlines():
        if '#include <...> search starts here:' in line:
            active = True
        elif 'End of search list.' in line:
            break
        elif active and line.strip():
            paths.append(line.strip().removesuffix(' (framework directory)'))
    return paths

@lru_cache(maxsize=64)
def probe_compiler(executable, directory, language, options):
    env = dict(os.environ, LC_ALL='C', LANG='C')
    result = subprocess.run([executable, *options, '-E', '-dM', '-x', language, '-v', '-'],
                            input='', capture_output=True, text=True, errors='replace',
                            cwd=directory, env=env, timeout=30)
    paths = include_search(result.stderr)
    if result.returncode or not paths:
        raise RuntimeError('Cannot discover GCC system includes: ' + executable)
    macros = {}
    for line in result.stdout.splitlines():
        match = re.fullmatch(r'#define ([A-Za-z_]\w*)(?: (.*))?', line)
        if match:
            macros[match.group(1)] = match.group(2) or ''
    if not macros:
        raise RuntimeError('Cannot discover GCC predefined macros: ' + executable)
    return tuple(str((Path(directory) / path).resolve()) for path in paths), macros

# Inspect differences without redefining compiler identity, ABI or intrinsic types.
# GCC type macros are not a safe substitute for Clang's actual target type system.
TYPE_MACROS = ('__INT_FAST16_TYPE__', '__UINT_FAST16_TYPE__', '__INT_FAST32_TYPE__',
               '__UINT_FAST32_TYPE__', '__SIZE_TYPE__', '__PTRDIFF_TYPE__',
               '__INTPTR_TYPE__', '__UINTPTR_TYPE__', '__INTMAX_TYPE__',
               '__UINTMAX_TYPE__', '__SIZEOF_INT__', '__SIZEOF_LONG__',
               '__SIZEOF_POINTER__', '__BYTE_ORDER__')

@lru_cache(maxsize=32)
def supports_target(target):
    try:
        tu = cindex.Index.create().parse('staranalyzer_probe.c', args=['--target=' + target],
            unsaved_files=[('staranalyzer_probe.c', 'int probe;')])
        return not any(d.severity >= cindex.Diagnostic.Error for d in tu.diagnostics)
    except cindex.TranslationUnitLoadError:
        return False

def select_target(target):
    if supports_target(target):
        return target, []
    return None, ['LibClang cannot parse target ' + target]

def fast16_compat_args(target, macros, args):
    # Newlib/GCC 8 uses int for fast16 on ESP32-S3; Clang 22 uses short.
    # Match the build compiler's typedef selection, not its compiler identity.
    if target != 'xtensa-esp32s3-elf':
        return []
    expected = {'__INT_FAST16_TYPE__': 'int', '__UINT_FAST16_TYPE__': 'unsigned int',
                '__INT_FAST16_MAX__': '2147483647', '__UINT_FAST16_MAX__': '4294967295U',
                '__INT_FAST16_WIDTH__': '32'}
    if any(macros.get(k) != v for k, v in list(expected.items())[:2]):
        return []
    result = []
    for name in expected:
        if name not in macros:
            continue
        if any(a in ('-D' + name, '-U' + name) or a.startswith('-D' + name + '=') for a in args):
            return []
        if any(a in ('-D', '-U') and i + 1 < len(args) and args[i+1].split('=', 1)[0] == name
               for i, a in enumerate(args)):
            return []
        result.extend(['-U' + name, '-D' + name + '=' + macros[name]])
    return result

def normalize_toolchain(entry, source, directory, args):
    executable = command_args(entry)[0]
    target = cross_target(executable)
    if target is None:
        return args, []
    executable = shutil.which(executable) or str((directory / executable).resolve())
    language = source_language(entry, source)
    options = tuple(a for a in args if a.startswith(('-std=', '-march=', '-mcpu=', '-mabi=', '--sysroot=')))
    try:
        paths, macros = probe_compiler(executable, str(directory), language, options)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return None, [str(exc)]
    # Keep compiler-provided include order and prevent accidental host headers.
    selected, warnings = select_target(target)
    if selected is None:
        return None, warnings
    normalized = [a for a in args if a not in GCC_ONLY]
    normalized += ['--target=' + selected, '-nostdinc', '-nostdinc++']
    compatibility = fast16_compat_args(target, macros, args)
    if compatibility:
        normalized += compatibility
        warnings = warnings + ['GCC fast16 typedef compatibility enabled; native Clang target retained. Cross-compiler equivalence not guaranteed.']
    for path in paths:
        normalized += ['-isystem', path]
    return normalized, warnings

def compiler_type_evidence(entry, source, directory, args):
    executable = command_args(entry)[0]
    target = cross_target(executable)
    if target is None:
        return {}
    executable = shutil.which(executable) or str((directory / executable).resolve())
    options = tuple(a for a in args if a.startswith(('-std=', '-march=', '-mcpu=', '-mabi=', '--sysroot=')))
    _, macros = probe_compiler(executable, str(directory), source_language(entry, source), options)
    return {name: macros[name] for name in TYPE_MACROS if name in macros}

def clang_type_evidence(index, args, source):
    probe = source.parent / '__staranalyzer_type_probe.cpp'
    names = ('uint_fast16_t', 'uint_fast32_t', 'int_fast16_t', 'int_fast32_t', 'size_t')
    text = '#include <stdint.h>\n#include <stddef.h>\n' + '\n'.join(
        name + ' star_type_' + name + ';' for name in names)
    try:
        tu = index.parse(str(probe), args=args + ['-x', 'c++'],
                         unsaved_files=[(str(probe), text)])
        if any(d.severity >= cindex.Diagnostic.Error for d in tu.diagnostics):
            return {}
        return {c.spelling.removeprefix('star_type_'): c.type.get_canonical().spelling
                for c in tu.cursor.get_children() if c.spelling.startswith('star_type_')}
    except cindex.TranslationUnitLoadError:
        return {}

def diagnostic_details(diagnostic):
    details = [str(diagnostic)]
    for child in diagnostic.children:
        details.extend(diagnostic_details(child))
    return details

def analyze_batch(task):
    root, entries = task[:2]
    index = cindex.Index.create()
    files, symbols, diagnostics, unresolved = [], [], [], []
    file_ids, symbol_ids, references, inputs = {}, {}, set(), {}
    parsed = 0
    keys = []
    failures = 0
    error_units = 0
    parse_seconds = walk_seconds = 0.0
    dependencies = {}
    cacheable = True

    @lru_cache(maxsize=32768)
    def local_path(name):
        path = Path(name).resolve()
        try:
            relative = path.relative_to(root)
        except ValueError:
            return None
        if any(part in ('.pio', '.git', 'analysis-out') for part in relative.parts):
            return None
        return path

    def local(file):
        return local_path(file.name) if file else None

    def location(loc):
        path = local(loc.file)
        if path is None:
            return None
        if path not in file_ids:
            file_ids[path] = len(files)
            files.append(path.relative_to(root).as_posix())
            inputs[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
        return [file_ids[path], loc.line, loc.column]

    def qualified(cursor):
        parts = []
        while cursor and cursor.kind.name != 'TRANSLATION_UNIT':
            if cursor.spelling:
                parts.append(cursor.displayname if cursor.kind.name in METHODS else cursor.spelling)
            cursor = cursor.semantic_parent
        return '.'.join(reversed(parts))

    def symbol(cursor):
        if cursor is None:
            return -1
        tag = cursor.kind.name
        kind = 'NamedType' if tag in TYPES else 'Method' if tag in METHODS else KINDS.get(tag)
        if kind is None:
            return -1
        loc = location(cursor.location)
        if loc is None or not cursor.spelling:
            return -1
        key = cursor.get_usr() or (tag, files[loc[0]], loc[1], loc[2])
        if key not in symbol_ids:
            name = qualified(cursor) or cursor.spelling
            parent = cursor.semantic_parent
            owner = None
            member = -1
            while parent and parent.kind.name != 'TRANSLATION_UNIT':
                if parent.kind.name in METHODS and member < 0:
                    member = symbol(parent)
                if parent.kind.name in TYPES:
                    owner = qualified(parent)
                    break
                parent = parent.semantic_parent
            if tag == 'VAR_DECL' and member >= 0:
                kind = 'Local'
            symbol_ids[key] = len(symbols)
            keys.append(key)
            symbols.append(dict(Name=name, Kind=kind, Owner=owner, Declarations=[],
                                Base=None, Interfaces=[], SourceSpans=[], ContainingMember=member,
                                ValueType=cursor.type.spelling or None, TypeKind=TYPES.get(tag),
                                Flags=0, Implements=[]))
        sid = symbol_ids[key]
        record = symbols[sid]
        if loc not in record['Declarations']:
            record['Declarations'].append(loc)
        start, end = location(cursor.extent.start), location(cursor.extent.end)
        if start and end and start[0] == end[0]:
            span = start + end[1:]
            if span not in record['SourceSpans']:
                record['SourceSpans'].append(span)
        return sid

    def walk(cursor, owner=-1, invoked=-1):
        tag = cursor.kind.name
        if tag != 'TRANSLATION_UNIT' and local(cursor.location.file) is None:
            return
        sid = symbol(cursor) if cursor.kind.is_declaration() or tag == 'MACRO_DEFINITION' else -1
        if sid >= 0:
            owner = sid
        if tag in REFS:
            target = cursor.referenced
            tid = symbol(target)
            loc = location(cursor.location)
            if tid >= 0 and loc:
                if tag == 'CXX_BASE_SPECIFIER' and owner >= 0:
                    record = symbols[owner]
                    name = symbols[tid]['Name']
                    if not record['Base']:
                        record['Base'] = name
                    elif name != record['Base'] and name not in record['Interfaces']:
                        record['Interfaces'].append(name)
                if tag == 'CALL_EXPR':
                    references.add((tid, *loc, owner, 4))
                    invoked = tid
                elif tid != invoked:
                    references.add((tid, *loc, owner, 0))
        for child in cursor.get_children():
            walk(child, owner, invoked)

    for ordinal, entry, directory, source in entries:
        relative = source.relative_to(root).as_posix()
        prefix = '[' + relative + '] '
        original_args = compiler_args(entry, source, directory)
        args, tool_errors = normalize_toolchain(entry, source, directory, original_args)
        if tool_errors:
            diagnostics.extend(prefix + error for error in tool_errors)
        if args is None:
            failures += 1
            continue
        inputs['command:' + str(ordinal) + ':' + str(source)] = json.dumps(args)
        evidence = compiler_type_evidence(entry, source, directory, original_args)
        if evidence:
            inputs['gcc-types:' + str(ordinal)] = json.dumps(evidence, sort_keys=True)
        previous = Path.cwd()
        try:
            os.chdir(directory)
            local_path.cache_clear()
            started = time.perf_counter()
            parse_source = source
            unsaved = None
            if not source.is_file() and source.name.endswith('.ino.cpp'):
                sketch = source.with_suffix('')
                if sketch.is_file():
                    # Direct sketch parsing is an approximation, not Arduino prototype generation.
                    # Use the original sketch path so declarations refer to existing source.
                    parse_source = sketch
                    args = args + ['-x', 'c++', '-include', 'Arduino.h']
                    diagnostics.append(prefix + 'Generated Arduino source missing; parsed original sketch with Arduino.h; automatic prototypes not reconstructed.')
                else:
                    failures += 1
                    diagnostics.append(prefix + 'Generated Arduino source and original sketch missing.')
                    continue
            if not parse_source.is_file():
                failures += 1
                diagnostics.append(prefix + 'Source file missing.')
                continue
            if any('fast16 typedef compatibility' in warning for warning in tool_errors):
                actual = clang_type_evidence(index, args, parse_source)
                if actual.get('int_fast16_t') != 'int' or actual.get('uint_fast16_t') != 'unsigned int':
                    diagnostics.append(prefix + 'GCC fast16 compatibility verification failed: ' + json.dumps(actual, sort_keys=True))
            tu = index.parse(str(parse_source), args=args, unsaved_files=unsaved,
                             options=cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD)
            parse_seconds += time.perf_counter() - started
            parsed += 1
            if len(task) > 2:
                # Include every resolved dependency, including SDK/system headers.
                # Capture hashes before the AST walk; a later validation detects edits.
                try:
                    for included in tu.get_includes():
                        path = Path(included.include.name).resolve()
                        dependencies[str(path)] = file_digest(path)
                    dependencies[str(parse_source)] = file_digest(parse_source)
                except OSError:
                    cacheable = False
            errors = [str(d) for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error]
            if errors and evidence:
                diagnostics.append(prefix + 'GCC target type macros: ' + json.dumps(evidence, sort_keys=True))
                actual_types = clang_type_evidence(index, args, parse_source)
                if actual_types:
                    diagnostics.append(prefix + 'Clang canonical header types: ' + json.dumps(actual_types, sort_keys=True))
            for diagnostic in tu.diagnostics:
                if diagnostic.severity >= cindex.Diagnostic.Error:
                    diagnostics.extend(prefix + detail for detail in diagnostic_details(diagnostic))
            error_units += bool(errors)
            started = time.perf_counter()
            walk(tu.cursor)
            walk_seconds += time.perf_counter() - started
        except cindex.TranslationUnitLoadError as exc:
            failures += 1
            diagnostics.append(prefix + str(exc))
        finally:
            os.chdir(previous)
    result = (keys, symbols, files, references, inputs, diagnostics, parsed, failures, error_units, parse_seconds, walk_seconds)
    if len(task) > 2:
        return result, dependencies if cacheable else None
    return result

def assembly_evidence(entry, directory, source):
    # GCC preprocessor resolves target guards and macro-expanded labels.
    # This is evidence, not a compiler-resolved reference graph.
    args = compiler_args(entry, source, directory)
    executable = command_args(entry)[0]
    if source_language(entry, source) == 'assembler':
        text = source.read_text(encoding='utf-8-sig')
    else:
        result = subprocess.run([executable, *args, '-E', str(source)],
                                cwd=directory, capture_output=True, text=True,
                                errors='replace', timeout=60)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or 'Assembly preprocessing failed')
        text = result.stdout
    return parse_assembly_evidence(text, source, directory), hashlib.sha256(text.encode()).hexdigest()

def parse_assembly_evidence(text, source=None, directory=None):
    labels, exports, calls = set(), set(), set()
    active = True
    for line in text.splitlines():
        marker = re.match(r'^\s*#\s*(?:line\s+)?\d+\s+("(?:[^"\\]|\\.)*")', line)
        if marker and source is not None:
            try:
                name = json.loads(marker.group(1))
            except ValueError:
                name = marker.group(1)[1:-1]
            active = not name.startswith('<') and (directory / name).resolve() == source.resolve()
            continue
        if not active:
            continue
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        match = re.match(r'([A-Za-z_.$][\w.$]*):', line)
        if match:
            labels.add(match.group(1))
            line = line[match.end():].strip()
        match = re.match(r'\.(?:global|globl)\s+([A-Za-z_.$][\w.$]*)', line)
        if match:
            exports.add(match.group(1))
        match = re.match(r'(?:call(?:0|4|8|12)?|jal|bl)\s+([A-Za-z_.$][\w.$]*)\s*(?:$|[#;])', line)
        if match:
            calls.add(match.group(1))
    return dict(labels=sorted(labels), exports=sorted(exports), direct_calls=sorted(calls))

@lru_cache(maxsize=32768)
def digest_cached(path, size, mtime, ctime):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def file_digest(path):
    stat = path.stat()
    return digest_cached(str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

def cache_namespace(library):
    # Explicit native library is required until default library resolution is fingerprinted.
    if not library:
        return None
    try:
        binding = version('libclang')
    except PackageNotFoundError:
        binding = 'unknown'
    return hashlib.sha256(json.dumps([
        file_digest(Path(__file__)), file_digest(Path(library)), binding,
        file_digest(Path(cindex.__file__)), sys.version,
        sorted(os.environ.items())
    ], sort_keys=True).encode()).hexdigest()

@lru_cache(maxsize=65536)
def directory_topology(path):
    folder = Path(path)
    if not folder.is_dir():
        return 'missing'
    rows = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.name in ('.git', 'analysis-out'):
                continue
            if entry.is_symlink() or (hasattr(Path(entry.path), 'is_junction') and Path(entry.path).is_junction()):
                rows.append((entry.name, 'link', str(Path(entry.path).resolve())))
            elif entry.is_dir(follow_symlinks=False):
                rows.append((entry.name, 'dir', directory_topology(str(Path(entry.path)))))
            else:
                rows.append((entry.name, 'file'))
    return hashlib.sha256(json.dumps(sorted(rows)).encode()).hexdigest()

@lru_cache(maxsize=65536)
def resolved_include(directory, path):
    return str((Path(directory) / path).resolve())

def include_roots(args, directory, source):
    roots = {str(source.parent)}
    switches = ('-isystem', '-iquote', '-idirafter', '-I')
    i = 0
    while i < len(args):
        arg = args[i]
        for flag in switches:
            if arg == flag:
                if i + 1 < len(args):
                    i += 1
                    roots.add(resolved_include(str(directory), args[i]))
                break
            if arg.startswith(flag) and len(arg) > len(flag):
                roots.add(resolved_include(str(directory), arg[len(flag):]))
                break
        i += 1
    return sorted(roots)

@lru_cache(maxsize=256)
def resolved_compiler(executable, directory):
    return Path(shutil.which(executable) or (Path(directory) / executable)).resolve()

def batch_cache_key(task, namespace):
    root, entries = task[:2]
    commands = []
    for ordinal, entry, directory, source in entries:
        executable = command_args(entry)[0]
        resolved = resolved_compiler(executable, str(directory))
        original = compiler_args(entry, source, directory)
        if any(a.startswith(('@', '-fmodule', '-include-pch', '-include-pth', '--sysroot', '-isysroot', '-ivfsoverlay')) for a in original):
            return None
        args, warnings = normalize_toolchain(entry, source, directory, original)
        if args is None:
            return None
        topology = [(path, directory_topology(path)) for path in include_roots(args, directory, source)]
        commands.append([ordinal, entry, str(directory), str(source),
                         file_digest(resolved), source.is_file(), args, topology])
    return hashlib.sha256(json.dumps([namespace, str(root), commands], sort_keys=True).encode()).hexdigest()

def prune_cache(cache_dir, active_paths, started):
    # Only remove files owned by this project's cache. Keep recently modified
    # files to reduce interference with another indexing process.
    removed = released = 0
    for path in cache_dir.iterdir():
        if path in active_paths or path.is_symlink() or not path.is_file():
            continue
        if not re.fullmatch(r'[0-9a-f]{64}\.json(?:\.gz)?|\.cache-[A-Za-z0-9_-]+\.tmp|[0-9a-f]{64}\.tmp', path.name):
            continue
        try:
            stat = path.stat()
            if stat.st_mtime >= started - 3600:
                continue
            path.unlink()
            removed += 1
            released += stat.st_size
        except OSError:
            continue
    return removed, released

def cache_read(path, timings=None, dependencies=None):
    # Profile separately without changing dependency validation semantics.
    phase = time.perf_counter()
    try:
        with gzip.open(path, 'rb') as stream:
            payload = stream.read()
        if timings is not None:
            timings['gzip'] += time.perf_counter() - phase
        phase = time.perf_counter()
        if orjson is not None:
            try:
                record = orjson.loads(payload)
            except ValueError:
                record = json.loads(payload)
        else:
            record = json.loads(payload)
        if timings is not None:
            timings['json'] += time.perf_counter() - phase
        if not record['dependencies']:
            return None
        phase = time.perf_counter()
        valid = all(file_digest(Path(name)) == digest for name, digest in record['dependencies'].items())
        if timings is not None:
            timings['dependencies'] += time.perf_counter() - phase
        if not valid:
            return None
        result = record['result']
        # JSON arrays cannot be used as symbol IDs without restoring tuple fallback keys.
        result[0] = [tuple(k) if isinstance(k, list) else k for k in result[0]]
        result[9] = result[10] = 0.0
        if dependencies is not None:
            dependencies.update(record['dependencies'])
        return result
    except (OSError, EOFError, ValueError, KeyError, TypeError, IndexError):
        return None

def cache_write(path, result, dependencies):
    if not dependencies or result[7] or result[8] or any('verification failed' in d for d in result[5]):
        return
    temp = None
    try:
        if any(file_digest(Path(name)) != digest for name, digest in dependencies.items()):
            return
        # Reserve disk space for publishing index shards and manifest.
        if shutil.disk_usage(path.parent).free < 128 * 1024 * 1024:
            return
        payload = list(result)
        payload[3] = sorted(payload[3])
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.cache-', suffix='.tmp', delete=False) as stream:
            temp = Path(stream.name)
        record = dict(result=payload, dependencies=dependencies)
        if orjson is not None:
            try:
                encoded = orjson.dumps(record)
            except (TypeError, ValueError):
                encoded = json.dumps(record, separators=(',', ':')).encode('utf-8')
        else:
            encoded = json.dumps(record, separators=(',', ':')).encode('utf-8')
        with gzip.open(temp, 'wb', compresslevel=1) as stream:
            stream.write(encoded)
        os.replace(temp, path)
    except OSError as exc:
        print('C/C++ cache write skipped: ' + str(exc), file=sys.stderr, flush=True)
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

def whole_cache_read(path):
    try:
        with gzip.open(path, 'rb') as stream:
            payload = stream.read()
        record = json.loads(payload) if orjson is None else orjson.loads(payload)
        dependencies = record['dependencies']
        if not dependencies or not all(file_digest(Path(name)) == digest for name, digest in dependencies.items()):
            return None
        result = record['result']
        if result['Engine'] != 'LibClang' or not result['Symbols']:
            return None
        result['References'] = [tuple(ref) for ref in result['References']]
        return result
    except (OSError, EOFError, ValueError, KeyError, TypeError, IndexError):
        return None

def whole_cache_write(path, result, dependencies):
    temp = None
    try:
        if not dependencies or not all(file_digest(Path(name)) == digest for name, digest in dependencies.items()):
            return
        if shutil.disk_usage(path.parent).free < 128 * 1024 * 1024:
            return
        record = dict(result=result, dependencies=dependencies)
        try:
            payload = orjson.dumps(record) if orjson is not None else json.dumps(record, separators=(',', ':')).encode('utf-8')
        except (ValueError, TypeError):
            payload = json.dumps(record, separators=(',', ':')).encode('utf-8')
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.cache-', suffix='.tmp', delete=False) as stream:
            temp = Path(stream.name)
        with gzip.open(temp, 'wb', compresslevel=1) as stream:
            stream.write(payload)
        os.replace(temp, path)
    except OSError as exc:
        print('C/C++ whole cache write skipped: ' + str(exc), file=sys.stderr, flush=True)
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

def merge_symbol(previous, record, fid, sid):
    # Keep the first occurrence's metadata and base ordering. Coordinates are
    # accumulated in sets, then sorted once after all translation units merge.
    declarations = ((fid[p[0]], *p[1:]) for p in record['Declarations'])
    spans = ((fid[p[0]], *p[1:]) for p in record['SourceSpans'])
    if previous is None:
        record['Declarations'] = set(declarations)
        record['SourceSpans'] = set(spans)
        owner = record['ContainingMember']
        record['ContainingMember'] = sid[owner] if owner >= 0 else -1
        return record
    previous['Declarations'].update(declarations)
    previous['SourceSpans'].update(spans)
    if record['Base'] or record['Interfaces']:
        bases = [previous['Base'], *previous['Interfaces'], record['Base'], *record['Interfaces']]
        bases = list(dict.fromkeys(b for b in bases if b))
        previous['Base'] = bases[0] if bases else None
        previous['Interfaces'] = bases[1:]
    return previous

def finalize_symbols(symbols):
    for record in symbols:
        for field in ('Declarations', 'SourceSpans'):
            record[field] = [list(p) for p in sorted(record[field])]

def analyze(database, workers=None):
    total_started = time.perf_counter()
    cache_started = time.time()
    root = database.parent.resolve()
    entries = json.loads(database.read_text(encoding='utf-8-sig'))
    selected, skipped = [], []
    for ordinal, entry in enumerate(entries):
        directory = Path(entry['directory']).resolve()
        source = (directory / entry['file']).resolve()
        if source.is_relative_to(root) and not any(p in ('.pio', '.git', 'analysis-out') for p in source.relative_to(root).parts):
            language = source_language(entry, source)
            if language.startswith('assembler'):
                skipped.append((ordinal, entry, directory, source))
            else:
                selected.append((ordinal, entry, directory, source))
    if not selected:
        raise RuntimeError('No project C/C++ translation units selected.')
    workers = workers if workers is not None else int(os.environ.get('STARANALYZER_WORKERS', min(8, os.cpu_count() or 1)))
    if workers < 1:
        raise ValueError('STARANALYZER_WORKERS must be positive')
    workers = min(workers, len(selected))
    # Fixed batches preserve merge order independent of worker count.
    batch_size = 1 if os.environ.get('STARANALYZER_CPP_CACHE') == '1' and os.environ.get('STARANALYZER_CPP_CACHE_TU') == '1' else 4
    tasks = [(root, selected[i:i + batch_size]) for i in range(0, len(selected), batch_size)]
    workers = min(workers, len(tasks))
    targets = sorted({t for _, entry, _, _ in selected if (t := cross_target(command_args(entry)[0]))})
    library = discover_libclang(targets)
    if library:
        configure_libclang(library)
        print('C/C++ LibClang: ' + library, file=sys.stderr, flush=True)
    for target in targets:
        actual, warnings = select_target(target)
        if actual is None:
            raise RuntimeError('; '.join(warnings) + '. Set STARANALYZER_LIBCLANG to a compatible library.')
        print('C/C++ native target: ' + actual, file=sys.stderr, flush=True)
    print(f'C/C++: {len(selected)}/{len(entries)} translation units; {workers} workers; assembly excluded={len(skipped)}', file=sys.stderr, flush=True)
    started = time.perf_counter()
    setup_time = started - total_started
    files, symbols = [], []
    diagnostics = []
    file_ids, symbol_ids, inputs, references = {}, {}, {}, set()
    for ordinal, entry, directory, source in skipped:
        prefix = '[' + source.relative_to(root).as_posix() + '] '
        try:
            evidence, digest = assembly_evidence(entry, directory, source)
            inputs['assembly:' + str(ordinal) + ':' + str(source)] = digest
            diagnostics.append(prefix + 'Assembly TU excluded from C/C++ AST; preprocessed syntax evidence (not resolved references): ' + json.dumps(evidence, sort_keys=True))
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            diagnostics.append(prefix + 'Assembly TU excluded; preprocessing failed: ' + str(exc))
    assembly_time = time.perf_counter() - started
    phase = time.perf_counter()
    parsed = failures = error_units = done = 0
    parse_seconds = walk_seconds = 0.0
    digest_cached.cache_clear()
    directory_topology.cache_clear()
    resolved_include.cache_clear()
    resolved_compiler.cache_clear()
    probe_compiler.cache_clear()
    namespace = cache_namespace(library) if os.environ.get('STARANALYZER_CPP_CACHE') == '1' else None
    cache_override = os.environ.get('STARANALYZER_CPP_CACHE_DIR')
    cache_dir = (Path(cache_override).expanduser().resolve() / hashlib.sha256(str(root).encode()).hexdigest()[:24]
                 if cache_override else root / '.git' / 'staranalyzer-cache' / 'cpp')
    if namespace and not cache_override and not (root / '.git').is_dir():
        # Linked worktrees and submodules use a .git pointer file.
        try:
            result = subprocess.run(['git', '-C', str(root), 'rev-parse',
                                     '--path-format=absolute', '--git-path', 'staranalyzer-cache/cpp'],
                                    capture_output=True, text=True, check=True)
            cache_dir = Path(result.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            namespace = None
    if namespace:
        cache_dir.mkdir(parents=True, exist_ok=True)
        print('C/C++ cache directory: ' + str(cache_dir), file=sys.stderr, flush=True)
        print('C/C++ cache JSON codec: ' + ('orjson' if orjson is not None else 'stdlib'), file=sys.stderr, flush=True)
        print('Experimental C/C++ cache enabled; explicit include topology and dependency contents checked.', file=sys.stderr, flush=True)
        diagnostics.append('Experimental C/C++ cache enabled; implicit search paths, symlink target topology and untracked compiler inputs may require a full index.')
    namespace_time = time.perf_counter() - phase
    key_time = read_time = write_time = merge_time = wait_time = 0.0
    cache_read_timings = dict(gzip=0.0, json=0.0, dependencies=0.0)
    cached, pending, cache_paths = {}, [], {}
    whole_path = None
    whole_dependencies = {}
    whole_valid = True
    for i, task in enumerate(tasks):
        if namespace:
            phase = time.perf_counter()
            try:
                key = batch_cache_key(task, namespace)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                key = None
            key_time += time.perf_counter() - phase
            if key is not None:
                cache_paths[i] = cache_dir / (key + '.json.gz')
    if namespace and len(cache_paths) == len(tasks):
        active_paths = set(cache_paths.values())
        if os.environ.get('STARANALYZER_CPP_CACHE_WHOLE') == '1' and not any('preprocessing failed' in d for d in diagnostics):
            whole_key = hashlib.sha256(json.dumps(['whole-v1', namespace, [p.name for p in cache_paths.values()], inputs, diagnostics], sort_keys=True).encode()).hexdigest()
            whole_path = cache_dir / (whole_key + '.json.gz')
            active_paths.add(whole_path)
        try:
            removed, released = prune_cache(cache_dir, active_paths, cache_started)
            print(f'C/C++ cache cleanup: removed={removed}, released={released / 1048576:.2f} MiB', file=sys.stderr, flush=True)
        except OSError as exc:
            print('C/C++ cache cleanup skipped: ' + str(exc), file=sys.stderr, flush=True)
    if whole_path is not None:
        phase = time.perf_counter()
        whole = whole_cache_read(whole_path)
        print(f'C/C++ whole cache: {"hit" if whole is not None else "miss"}, read_validate={time.perf_counter()-phase:.3f}s', file=sys.stderr, flush=True)
        if whole is not None:
            print(f'C/C++ finished: parsed={len(selected)}, failed=0, error TU=0, cached TU={len(selected)}, fresh parsed TU=0, whole cache hit, elapsed={time.perf_counter()-started:.3f}s', file=sys.stderr, flush=True)
            return whole
    for i, task in enumerate(tasks):
        if i in cache_paths:
            phase = time.perf_counter()
            deps = {}
            hit = cache_read(cache_paths[i], cache_read_timings, deps if whole_path is not None else None)
            read_time += time.perf_counter() - phase
            if hit is not None:
                cached[i] = hit
                if whole_path is not None:
                    whole_valid = whole_valid and bool(deps) and all(whole_dependencies.get(k, v) == v for k, v in deps.items())
                    whole_dependencies.update(deps)
                continue
        pending.append((i, task + (True,) if i in cache_paths else task))
    if namespace:
        print('C/C++ cache read profile seconds: ' + ', '.join(f'{key}={value:.3f}' for key, value in cache_read_timings.items()), file=sys.stderr, flush=True)
    hit_units = sum(len(tasks[i][1]) for i in cached)
    pending_units = len(selected) - hit_units
    print(f'C/C++ cache: {len(cached)} hit batches, {len(pending)} pending batches; hit TU={hit_units}, pending TU={pending_units}, batch size={batch_size}', file=sys.stderr, flush=True)
    pool = ProcessPoolExecutor(max_workers=min(workers, len(pending)), initializer=initialize_worker, initargs=(library,)) if workers > 1 and pending else None
    try:
        fresh = iter(pool.map(analyze_batch, [task for _, task in pending]) if pool else map(analyze_batch, [task for _, task in pending]))
        for batch_id, task in enumerate(tasks):
            if batch_id in cached:
                result = cached[batch_id]
            elif batch_id in cache_paths:
                phase = time.perf_counter()
                result, dependencies = next(fresh)
                wait_time += time.perf_counter() - phase
                phase = time.perf_counter()
                cache_write(cache_paths[batch_id], result, dependencies)
                if whole_path is not None:
                    whole_valid = whole_valid and bool(dependencies) and all(whole_dependencies.get(k, v) == v for k, v in dependencies.items())
                    whole_dependencies.update(dependencies)
                write_time += time.perf_counter() - phase
            else:
                phase = time.perf_counter()
                result = next(fresh)
                wait_time += time.perf_counter() - phase
            phase = time.perf_counter()
            keys, records, batch_files, refs, hashes, errors, ok, failed, bad, parse_time, walk_time = result
            fid = []
            for path in batch_files:
                if path not in file_ids:
                    file_ids[path] = len(files)
                    files.append(path)
                fid.append(file_ids[path])
            sid = []
            for key in keys:
                if key not in symbol_ids:
                    symbol_ids[key] = len(symbols)
                    symbols.append(None)
                sid.append(symbol_ids[key])
            for i, record in enumerate(records):
                target_id = sid[i]
                symbols[target_id] = merge_symbol(symbols[target_id], record, fid, sid)
            for target, file, line, column, owner, kind in refs:
                references.add((sid[target], fid[file], line, column, sid[owner] if owner >= 0 else -1, kind))
            inputs.update(hashes)
            diagnostics.extend(errors)
            parsed += ok
            failures += failed
            error_units += bad
            parse_seconds += parse_time
            walk_seconds += walk_time
            done += len(task[1])
            merge_time += time.perf_counter() - phase
            print(f'[{done}/{len(selected)}] {task[1][-1][3].relative_to(root)} | {time.perf_counter()-started:.1f}s | failed={failures}, error TU={error_units}', file=sys.stderr, flush=True)
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)
    phase = time.perf_counter()
    finalize_symbols(symbols)
    merge_time += time.perf_counter() - phase
    print(f'C/C++ finished: parsed={parsed}, failed={failures}, error TU={error_units}, cached TU={hit_units}, fresh parsed TU={parsed-hit_units}, parse CPU-wall sum={parse_seconds:.1f}s, walk sum={walk_seconds:.1f}s, elapsed={time.perf_counter()-started:.1f}s', file=sys.stderr, flush=True)
    if not parsed or not symbols:
        raise RuntimeError('No project C/C++ declarations indexed. ' + '; '.join(diagnostics[:10]))
    # Collapse repeated compatibility notices without removing failure diagnostics.
    compatibility = 'GCC fast16 typedef compatibility enabled; native Clang target retained. Cross-compiler equivalence not guaranteed.'
    count = sum(d.endswith('] ' + compatibility) for d in diagnostics)
    if count:
        diagnostics = [d for d in diagnostics if not d.endswith('] ' + compatibility)]
        diagnostics.append(compatibility + f' ({count} TU)')
    phase = time.perf_counter()
    inputs['targets'] = json.dumps(targets)
    if library:
        inputs['libclang'] = file_digest(Path(library))
    fingerprint = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    result = dict(Fingerprint=fingerprint, Symbols=symbols, Files=files,
                Diagnostics=sorted(set(diagnostics)), Unresolved=[],
                References=sorted(references), Engine='LibClang',
                AnalysisLevel='PartialCompilerIndex' if diagnostics or failures else 'CompilerIndex')
    if whole_path is not None and whole_valid and parsed == len(selected) and not failures and not error_units and not any('verification failed' in d for d in diagnostics):
        whole_started = time.perf_counter()
        whole_cache_write(whole_path, result, whole_dependencies)
        print(f'C/C++ whole cache write seconds: {time.perf_counter()-whole_started:.3f}', file=sys.stderr, flush=True)
    finalize_time = time.perf_counter() - phase
    print(f'C/C++ profile seconds: setup={setup_time:.3f}, assembly={assembly_time:.3f}, namespace={namespace_time:.3f}, cache_key={key_time:.3f}, cache_read_validate={read_time:.3f}, cache_write={write_time:.3f}, worker_wait={wait_time:.3f}, merge={merge_time:.3f}, finalize={finalize_time:.3f}, backend_total={time.perf_counter()-total_started:.3f}', file=sys.stderr, flush=True)
    return result

if __name__ == '__main__':
    try:
        result = analyze(Path(sys.argv[1]).resolve())
        started = time.perf_counter()
        payload = json.dumps(result, ensure_ascii=False)
        print(payload)
        print(f'C/C++ serialization and stdout seconds: {time.perf_counter()-started:.3f}', file=sys.stderr, flush=True)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
