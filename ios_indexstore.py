"""Read compiler occurrences via libIndexStore C API, without an LSP round trip."""
import ctypes as C
import hashlib
import os
import subprocess
import sys
from pathlib import Path

P = C.c_void_p
U = C.c_uint
R = C.c_uint64
B = C.c_bool


class StringRef(C.Structure):
    _fields_ = [('data', P), ('length', C.c_size_t)]

    def text(self):
        return C.string_at(self.data, self.length).decode('utf-8', errors='replace') if self.length else ''


def read_store(root, store_path, library, files):
    lib = C.CDLL(str(library))

    def bind(name, result, *args):
        f = getattr(lib, 'indexstore_' + name)
        f.restype, f.argtypes = result, list(args)
        return f

    string_cb = C.CFUNCTYPE(B, P, StringRef)
    pointer_cb = C.CFUNCTYPE(B, P, P)
    create = bind('store_create', P, C.c_char_p, C.POINTER(P))
    dispose = bind('store_dispose', None, P)
    units_apply = bind('store_units_apply_f', B, P, U, P, string_cb)
    unit_create = bind('unit_reader_create', P, P, C.c_char_p, C.POINTER(P))
    unit_dispose = bind('unit_reader_dispose', None, P)
    deps_apply = bind('unit_reader_dependencies_apply_f', B, P, P, pointer_cb)
    dep_kind = bind('unit_dependency_get_kind', U, P)
    dep_name = bind('unit_dependency_get_name', StringRef, P)
    dep_path = bind('unit_dependency_get_filepath', StringRef, P)
    workdir = bind('unit_reader_get_working_dir', StringRef, P)
    record_create = bind('record_reader_create', P, P, C.c_char_p, C.POINTER(P))
    record_dispose = bind('record_reader_dispose', None, P)
    occurrences_apply = bind('record_reader_occurrences_apply_f', B, P, P, pointer_cb)
    occurrence_symbol = bind('occurrence_get_symbol', P, P)
    occurrence_roles = bind('occurrence_get_roles', R, P)
    occurrence_position = bind('occurrence_get_line_col', None, P, C.POINTER(U), C.POINTER(U))
    relations_apply = bind('occurrence_relations_apply_f', B, P, P, pointer_cb)
    relation_symbol = bind('symbol_relation_get_symbol', P, P)
    relation_roles = bind('symbol_relation_get_roles', R, P)
    symbol_usr = bind('symbol_get_usr', StringRef, P)
    symbol_name = bind('symbol_get_name', StringRef, P)
    symbol_kind = bind('symbol_get_kind', U, P)
    error_dispose = bind('error_dispose', None, P)
    error_description = bind('error_get_description', C.c_char_p, P)

    def open_reader(fn, *args):
        err = P()
        handle = fn(*args, C.byref(err))
        if not handle:
            message = error_description(err).decode('utf-8', 'replace') if err else 'unknown error'
            if err:
                error_dispose(err)
            raise RuntimeError(message)
        return handle

    def apply(fn, callback_type, args, handler):
        failures = []

        @callback_type
        def callback(_, value):
            try:
                handler(value)
                return True
            except Exception as exc:
                failures.append(exc)
                return False

        ok = fn(*args, None, callback)
        if failures:
            raise failures[0]
        if not ok:
            raise RuntimeError('IndexStore traversal stopped')

    store = open_reader(create, os.fsencode(store_path))
    tracked = {str((root / name).resolve()): i for i, name in enumerate(files)}
    records, rows, metadata = set(), set(), {}
    try:
        def on_unit(unit_name):
            unit = open_reader(unit_create, store, unit_name.text().encode())
            try:
                directory = Path(workdir(unit).text())

                def on_dep(dep):
                    if dep_kind(dep) != 2:
                        return
                    path = str((directory / dep_path(dep).text()).resolve())
                    if path in tracked:
                        records.add((tracked[path], dep_name(dep).text()))

                apply(deps_apply, pointer_cb, (unit,), on_dep)
            finally:
                unit_dispose(unit)

        apply(units_apply, string_cb, (store, 1), on_unit)
        for fid, record_name in sorted(records):
            record = open_reader(record_create, store, record_name.encode())
            try:
                def on_occurrence(occ):
                    symbol = occurrence_symbol(occ)
                    usr = symbol_usr(symbol).text()
                    if not usr:
                        return
                    metadata[usr] = (symbol_name(symbol).text(), symbol_kind(symbol))
                    roles = occurrence_roles(occ)
                    line, col = U(), U()
                    occurrence_position(occ, C.byref(line), C.byref(col))
                    if not line.value or not col.value:
                        return
                    relations = []

                    def on_relation(rel):
                        related = relation_symbol(rel)
                        relations.append((relation_roles(rel), symbol_usr(related).text()))

                    apply(relations_apply, pointer_cb, (occ,), on_relation)
                    rows.add((usr, fid, line.value, col.value, roles, tuple(sorted(relations))))

                apply(occurrences_apply, pointer_cb, (record,), on_occurrence)
            finally:
                record_dispose(record)
    finally:
        dispose(store)
    return metadata, sorted(rows), len(records)


def compiler_index(root, store_path, library):
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=root).decode('utf-8').split('\0')
    files = sorted(p for p in tracked if Path(p).suffix in ('.swift', '.m', '.h', '.mm', '.c', '.cpp')
                   and not {'Pods', 'Carthage', 'build'}.intersection(Path(p).parts))
    source = [(root / p).read_bytes() for p in files]
    lines = [s.splitlines() for s in source]
    metadata, rows, records = read_store(root, store_path, library, files)
    # USRs provide unique compiler identities; display names need not be unique.
    declarations, parents, bases = {}, {}, {}
    locations = {}
    for usr, fid, line, col, roles, rels in rows:
        if line > len(lines[fid]) or col > len(lines[fid][line-1]) + 1:
            continue
        column = len(lines[fid][line-1][:col-1].decode('utf-8', 'replace').encode('utf-16-le')) // 2 + 1
        loc = (fid, line, column)
        locations[(fid, line, col)] = loc
        if roles & 3:
            declarations.setdefault(usr, set()).add(loc)
            for role, related in rels:
                if role & (1 << 9):
                    parents.setdefault(usr, set()).add(related)
        for role, related in rels:
            if role & (1 << 10):
                bases.setdefault(related, set()).add(usr)
    type_kinds = {5:'Enum', 6:'Struct', 7:'Class', 8:'Interface', 10:'Struct'}
    method_kinds = {12, 16, 17, 18, 22, 23, 24}
    property_kinds = {19, 20, 21}
    ids = {usr: i for i, usr in enumerate(sorted(declarations))}

    def parent(usr):
        values = sorted(p for p in parents.get(usr, ()) if p in ids and p != usr)
        return values[0] if len(values) == 1 else None

    def full_name(usr, seen=()):
        name = metadata[usr][0] or usr
        p = parent(usr)
        return full_name(p, seen + (usr,)) + '.' + name if p and p not in seen else name

    def owner_type(usr):
        visited = {usr}
        p = parent(usr)
        while p and p not in visited:
            if metadata[p][1] in type_kinds:
                return full_name(p)
            visited.add(p)
            p = parent(p)
        return None

    symbols = []
    for usr in ids:
        name, kind = metadata[usr]
        k = ('NamedType' if kind in type_kinds else 'Method' if kind in method_kinds else
             'Property' if kind in property_kinds else 'Field' if kind in (14, 15) else
             'Parameter' if kind == 25 else 'Local' if kind == 13 and parent(usr) else 'Variable' if kind == 13 else 'Other')
        inherited = [p for p in sorted(bases.get(usr, ())) if p in metadata]
        cls = [metadata[p][0] for p in inherited if metadata[p][1] == 7]
        interfaces = [metadata[p][0] for p in inherited if metadata[p][1] == 8]
        p = parent(usr)
        symbols.append(dict(Name=full_name(usr), Kind=k, Owner=owner_type(usr),
                            Declarations=sorted(declarations[usr]), Base=cls[0] if len(cls)==1 else None,
                            Interfaces=interfaces, TypeKind=type_kinds.get(kind),
                            Flags=64 if kind in (17,18,20,21) else 0,
                            ContainingMember=ids[p] if p and metadata[p][1] in method_kinds else -1))
    references = set()
    for usr, fid, line, col, roles, rels in rows:
        loc = locations.get((fid, line, col))
        if usr not in ids or not loc or not roles & (4 | 8 | 16 | 32):
            continue
        callers = {ids[p] for role, p in rels if p in ids and role & (1 << 13)}
        owners = callers or {ids[p] for role, p in rels if p in ids and role & (1 << 16)}
        owner = next(iter(owners)) if len(owners) == 1 else -1
        kind = 4 if roles & 32 else 3 if roles & 24 == 24 else 2 if roles & 16 else 1 if roles & 8 else 0
        references.add((ids[usr], *loc, owner, kind))
    if not symbols:
        raise RuntimeError('No tracked project declarations in compiler index')
    fingerprint = hashlib.sha256()
    for name, content in zip(files, source):
        fingerprint.update(name.encode() + b'\0' + hashlib.sha256(content).digest())
    return dict(Fingerprint=fingerprint.hexdigest(), Symbols=symbols, Files=files,
                References=sorted(references), Unresolved=[], Engine='Compiler IndexStore',
                AnalysisLevel='CompilerIndex',
                Diagnostics=[f'Compiler IndexStore: {records} project records; {len(rows)} occurrences. Coverage depends on build targets and indexed declarations.'])


def try_index(root):
    if sys.platform != 'darwin' or os.environ.get('STARANALYZER_INDEXSTORE', '').lower() == 'off':
        return None
    explicit = os.environ.get('STARANALYZER_INDEXSTORE')
    candidates = [Path(explicit).expanduser()] if explicit else [
        root / '.derived-device/Index.noindex/DataStore',
        root / '.derived/Index.noindex/DataStore']
    store = next((p.resolve() for p in candidates if p.is_dir()), None)
    if store is None:
        return None
    developer = subprocess.check_output(['xcode-select', '-p'], text=True).strip()
    library = Path(developer) / 'Toolchains/XcodeDefault.xctoolchain/usr/lib/libIndexStore.dylib'
    return compiler_index(root, store, library)
