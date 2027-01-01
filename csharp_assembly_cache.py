"""Content-addressed CLR declaration metadata within the opted-in model DB."""
import hashlib
import json
from pathlib import Path
import sqlite3


MAX_PAYLOAD = 64 * 1024 * 1024
SET_SLOTS = (2, 12, 15)
SCHEMA = (
    (str,), (list,), (list,), (str, type(None)), (dict,), (dict,), (list,),
    (list,), (dict,), (list, type(None)), (list, type(None)), (dict,), (list,),
    (list, type(None)), (bool, type(None)), (list,), (str, type(None)),
    (int, type(None)), (dict,), (list, type(None)), (dict,), (dict,),
    (type(None),), (dict,), (dict,), (dict,), (type(None),), (dict,), (dict,), (dict,), (dict,), (dict,), (dict,), (dict,), (dict,), (dict,), (dict,), (dict,),
    (dict,), (dict,),
    (dict,), (dict,), (dict,), (dict,), (dict,),
    (dict,), (dict,), (dict,), (dict,),
    (dict,), (dict,), (dict,), (dict,),
)


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _engine():
    digest = hashlib.sha256(b'XanylizerAssemblyMetadata/3')
    for filename in ('csharp_assembly_types.py', 'csharp_assembly_cache.py', 'project_evidence.py'):
        digest.update(filename.encode())
        digest.update(Path(__file__).with_name(filename).read_bytes())
    return digest.hexdigest()


def _json_default(value):
    if isinstance(value, frozenset):
        return sorted(value)
    raise TypeError('Unsupported assembly metadata value')


def _immutable(value, depth=0):
    if depth > 32:
        raise ValueError('Excessive metadata nesting')
    if isinstance(value, list):
        return tuple(_immutable(item, depth + 1) for item in value)
    if isinstance(value, dict):
        return {key: _immutable(item, depth + 1) for key, item in value.items()}
    if type(value) in (str, int, bool, type(None)):
        return value
    raise ValueError('Invalid metadata value')


def _slot(value):
    return type(value) is int and 0 <= value < 16


def _array(values, predicate):
    return isinstance(values, list) and all(predicate(item) for item in values)


def _strings(values):
    return _array(values, lambda item: type(item) is str)


def _generic(value, depth=0):
    return (depth < 16 and isinstance(value, list) and len(value) == 2 and
            isinstance(value[0], str) and 0 < len(value[1]) <= 16 and
            _array(value[1], lambda item: _slot(item) or _generic(item, depth + 1))) if (
                isinstance(value, list) and len(value) == 2 and isinstance(value[1], list)) else False


def _signature(value):
    return (isinstance(value, list) and len(value) == 2 and
            isinstance(value[0], str) and _array(value[1], _strings))


def _valid_slots(row):
    for i, value in enumerate(row):
        if i in (4, 18, 21, 23, 24) and any(type(item) is not str for item in value.values()):
            return False
        if i in (5, 11) and not all(_signature(item) for item in value.values()):
            return False
        if i == 6 and not _array(value, _strings):
            return False
        if i == 7 and not (len(value) == 2 and (value[0] is None or _generic(value[0])) and
                           _array(value[1], _generic)):
            return False
        if i == 8 and not all(_slot(item) for item in value.values()):
            return False
        if i in (9, 10) and value is not None and not (len(value) == 2 and _array(value, _slot)):
            return False
        if i == 13 and value is not None and not _generic(value):
            return False
        if i == 17 and value is not None and not _slot(value):
            return False
        if i == 19 and value is not None and not _strings(value):
            return False
        if i == 20 and any(not _array(item, lambda sig: isinstance(sig, list) and len(sig) == 2 and
                                         isinstance(sig[0], str) and _strings(sig[1])) for item in value.values()):
            return False
        if i == 25 and any(not (_slot(item) or _array(item, _slot)) for item in value.values()):
            return False
        if i == 27 and any((item != ['System.Collections.Generic.KeyValuePair' + chr(96) + '2', [0, 1]]
                            if name == 'ForeachCurrent' else
                            not (isinstance(item, list) and len(item) == 2 and
                                 type(item[0]) is int and item[0] == (0 if name == 'DictionaryKeys' else 1) and
                                 _strings(item[1]) and item[1] == sorted(set(item[1])))
                            if name in ('DictionaryKeys', 'DictionaryValues') else
                            not _generic(item) if name in ('Values', 'Keys', 'GetEnumerator') else
                            name not in ('TryGetValue', 'GetOrAdd') or item != [0, 1])
                           for name, item in value.items()):
            return False
        if i == 28 and any((item != '@external::System.Type' if name == 'CreateInstance' else
                           name != 'CreateInstanceOtherFormals' or not isinstance(item, list) or
                           not item or any(formal not in ('@external::System.AppDomain',
                                                         '@external::System.ActivationContext') for formal in item) or
                           item != sorted(set(item)) or value.get('CreateInstance') != '@external::System.Type')
                           for name, item in value.items()):
            return False
        if i == 29 and any(name not in ('ToList', 'Cast', 'OfType', 'AsEnumerable', 'Field', 'Select', 'Where', 'GroupBy', 'First', 'FirstOrDefault', 'ToDictionary', 'Count', 'OrderBy', 'GetCustomAttribute') or not _array(item,
                            lambda owner: type(owner) in (str, type(None)))
                           for name, item in value.items()):
            return False
        if i == 30 and any(name not in ('Cast', 'OfType') or not isinstance(item, list) or tuple(item) not in (
                ('System.Collections.IEnumerable', 'System.Collections.Generic.IEnumerable' + chr(96) + '1'),
                ('System.Linq.IQueryable', 'System.Linq.IQueryable' + chr(96) + '1'),
                ('System.Linq.ParallelQuery', 'System.Linq.ParallelQuery' + chr(96) + '1'),
                ('System.Data.EnumerableRowCollection', 'System.Data.EnumerableRowCollection' + chr(96) + '1'))
                for name, item in value.items()):
            return False
        if i == 31 and any(name not in ('AsEnumerable', 'Field', 'Select', 'Where', 'Any', 'ToArray') or
                           not isinstance(rows, list) or not rows or
                           any(not isinstance(row, list) or len(row) != 3 or
                               type(row[0]) is not int or not 0 <= row[0] <= 16 or
                               not isinstance(row[1], str) or not _strings(row[2]) for row in rows)
                           for name, rows in value.items()):
            return False
        if i == 32 and any(name not in ('GroupBy', 'First', 'FirstOrDefault', 'ToDictionary') or
                           not _array(rows_, lambda signature: signature is None or (
                               isinstance(signature, list) and len(signature) == 3 and
                               type(signature[0]) is int and 0 <= signature[0] <= 16 and
                               type(signature[1]) is str and _strings(signature[2])))
                           for name, rows_ in value.items()):
            return False
        if i == 33 and any(not isinstance(name, str) or not name or
                           not _array(counts, lambda count: type(count) is int and 0 <= count <= 32) or
                           len(counts) < 2 or counts[0] != 0 or any(count == 0 for count in counts[1:]) or
                           counts != sorted(counts) for name, counts in value.items()):
            return False
        if i == 34 and any((type(rows_) is not int or rows_ != 0) if name == 'Key' else (
                name not in ('Count', 'OrderBy') or not _array(rows_, lambda signature: signature is None or (
                    isinstance(signature, list) and len(signature) == 3 and type(signature[0]) is int and
                    0 <= signature[0] <= 16 and type(signature[1]) is str and _strings(signature[2]))))
                for name, rows_ in value.items()):
            return False
        if i == 35 and any(not isinstance(name, str) or not name or item != 'string'
                           for name, item in value.items()):
            return False
        if i == 36 and any(name != 'AppendFormat' or item != 'string_object' for name, item in value.items()):
            return False
        if i == 39 and any(name != 'ForEach' or type(item) is not int or item != 0 for name, item in value.items()):
            return False
        if i == 40 and any(name != 'GetBytes' or item != 'string_vector' for name, item in value.items()):
            return False
        if i == 43 and any(name != 'FromStream' or item != 'stream_image' for name, item in value.items()):
            return False
        if i == 41 and any(not isinstance(name, str) or not name or
                           not _array(counts, lambda count: type(count) is int and 0 <= count <= 32) or
                           not counts or counts.count(0) > 1 or not any(count > 0 for count in counts) or
                           counts != sorted(counts) for name, counts in value.items()):
            return False
        if i == 42 and any(name != 'GetCustomAttribute' or not _array(rows_, lambda signature:
                           signature is None or (isinstance(signature, list) and len(signature) == 3 and
                           type(signature[0]) is int and 0 <= signature[0] <= 16 and
                           isinstance(signature[1], str) and _strings(signature[2])))
                           for name, rows_ in value.items()):
            return False
        if i == 45 and any(name != 'For' or not _array(rows_, lambda signature:
                           isinstance(signature, list) and len(signature) == 3 and
                           type(signature[0]) is int and 0 <= signature[0] <= 16 and
                           isinstance(signature[1], str) and _strings(signature[2]))
                           for name, rows_ in value.items()):
            return False
        if i == 47 and any(name != 'SplitCharVector' or item is not True for name, item in value.items()):
            return False
        if i == 48 and any(name not in ('Show', 'RectangleToScreen', 'PointToScreen') or not _array(rows_, lambda signature:
                           isinstance(signature, list) and len(signature) == 2 and
                           isinstance(signature[0], str) and _strings(signature[1]))
                           for name, rows_ in value.items()):
            return False
        if i == 49 and any(name != 'ToArray' or type(item) is not int or item != 0
                           for name, item in value.items()):
            return False
        if i == 50 and any(name != "MatchString" or item is not True for name, item in value.items()):
            return False
        if i == 52 and any(name != 'ForEach' or item is not True for name, item in value.items()):
            return False
        if i == 51 and any(not (
                name == 'ListForeachCurrent' and type(item) is int and item == 0 or
                name == 'IteratorMoveNext' and item is True or
                name == 'ForeachCurrent' and isinstance(item, str) and
                item.startswith('@external::') and item[11:] and
                not any(c in item for c in ('<', '[', chr(96), '+'))) for name, item in value.items()):
            return False
    return True


def _decode(payload, inventory_enabled):
    data = json.loads(payload)
    if not isinstance(data, list) or len(data) != 4 or not isinstance(data[0], dict):
        raise ValueError('Invalid metadata payload')
    rows, extension_names, namespaces, exact_shapes = data
    if inventory_enabled:
        if not isinstance(extension_names, list) or any(
                type(name) not in (str, type(None)) for name in extension_names):
            raise ValueError('Invalid extension inventory')
        from csharp_assembly_types import ExtensionInventory, valid_extension_namespace
        inventory = ExtensionInventory()
        inventory.update(extension_names)
        if namespaces is None:
            inventory.scope_complete = False
        elif (not isinstance(namespaces, dict) or None in inventory or
              set(namespaces) != set(inventory) or any(
                  scopes is not None and (not isinstance(scopes, list) or not scopes or
                  not all(valid_extension_namespace(scope) for scope in scopes) or
                  len(set(scopes)) != len(scopes))
                  for scopes in namespaces.values())):
            raise ValueError('Invalid extension namespace inventory')
        else:
            inventory.namespaces = {name: None if scopes is None else set(scopes)
                                    for name, scopes in namespaces.items()}
        if (not isinstance(exact_shapes, dict) or set(exact_shapes) != set(inventory.exact_shapes) or
                any(not _array(owners, lambda owner: type(owner) in (str, type(None))) or
                    bool(owners) != (name in inventory) for name, owners in exact_shapes.items())):
            raise ValueError('Invalid exact extension candidate inventory')
        inventory.exact_shapes = exact_shapes
    elif extension_names is None and namespaces is None and exact_shapes is None:
        inventory = None
    else:
        raise ValueError('Unexpected extension inventory')
    found = {}
    for name, row in rows.items():
        if (not name or not isinstance(row, list) or not 4 <= len(row) <= len(SCHEMA) or
                any(type(value) not in SCHEMA[i] for i, value in enumerate(row)) or
                row[0] not in ('class', 'struct', 'interface', 'enum', 'delegate') or
                any(type(base) not in (str, type(None)) for base in row[1]) or not _valid_slots(row) or
                len(row) > 17 and row[0] == 'interface' and row[17] is not None and
                    (name != 'System.Collections.Generic.IList' + chr(96) + '1' or row[17] != 0) or
                len(row) > 40 and row[40] and (name != 'System.Text.Encoding' or row[0] != 'class' or
                                               'GetBytes' not in row[2]) or
                len(row) > 44 and row[44] and (row[0] != 'struct' or
                    row[44] != {'NonHandlerStruct': True} or type(row[44].get('NonHandlerStruct')) is not bool or
                    row[1][:1] != ['System.ValueType'] or chr(96) in name or row[14] is True) or
                len(row) > 51 and 'ListForeachCurrent' in row[51] and (
                    name != 'System.Collections.Generic.List' + chr(96) + '1' or row[0] != 'class' or
                    row[1][:1] != ['System.Object'] or 'GetEnumerator' not in row[2]) or
                len(row) > 51 and 'IteratorMoveNext' in row[51] and (
                    name != 'System.Collections.IEnumerator' or row[0] != 'interface' or 'MoveNext' not in row[2]) or
                len(row) > 52 and row[52] and (name != 'System.Array' or row[0] != 'class' or
                    row[1][:1] != ['System.Object'] or 'ForEach' not in row[2] or 'ForEach' in row[15]) or
                len(row) > 43 and row[43] and (name != 'System.Drawing.Image' or row[0] != 'class' or
                                               'FromStream' not in row[2]) or
                len(row) > 50 and row[50] and (name != 'System.Text.RegularExpressions.Regex' or
                                               row[0] != 'class' or row[1][:1] != ['System.Object'] or
                                               'Match' not in row[2])):
            raise ValueError('Invalid metadata type row')
        values = []
        for i, value in enumerate(row):
            if i in SET_SLOTS:
                if not isinstance(value, list) or any(type(item) is not str for item in value):
                    raise ValueError('Invalid metadata member set')
                values.append(frozenset(value))
            else:
                values.append(_immutable(value))
        found[name] = tuple(values)
    return found, inventory


class AssemblyMetadataCache:
    """Derived metadata only; inputs are still opened, validated and hashed."""

    def __init__(self, connection):
        self.connection = connection
        self.engine = _engine()
        self.hits = self.misses = self.writes = 0
        self.available = True
        try:
            connection.execute("""CREATE TABLE IF NOT EXISTS assembly_metadata (
                dll_hash TEXT NOT NULL, selection TEXT NOT NULL, engine TEXT NOT NULL,
                payload_hash TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(dll_hash, selection, engine))""")
        except sqlite3.Error:
            self.available = False

    def _key(self, dll_hash, member_names):
        return dll_hash, _digest(json.dumps(sorted(set(member_names)), separators=(',', ':')).encode()), self.engine

    @staticmethod
    def _integrity(key, payload):
        return _digest((':'.join(key) + '\n' + payload).encode('utf-8'))

    def get(self, dll_hash, member_names):
        key = self._key(dll_hash, member_names)
        if self.available:
            try:
                row = self.connection.execute(
                    'SELECT payload,payload_hash FROM assembly_metadata WHERE dll_hash=? AND selection=? AND engine=?',
                    key).fetchone()
                if (row and isinstance(row[0], str) and len(row[0]) <= MAX_PAYLOAD and
                        self._integrity(key, row[0]) == row[1]):
                    result = _decode(row[0], bool(member_names))
                    self.hits += 1
                    return result
            except (sqlite3.Error, ValueError, TypeError, RecursionError, OverflowError, AttributeError, IndexError):
                pass
        self.misses += 1
        return None

    def put(self, dll_hash, member_names, found, inventory):
        if not self.available:
            return
        key = self._key(dll_hash, member_names)
        try:
            names = sorted(inventory, key=lambda name: (name is not None, name or '')) if inventory is not None else None
            from csharp_assembly_types import ExtensionInventory
            namespaces = inventory.namespace_map() if isinstance(inventory, ExtensionInventory) else None
            exact_shapes = (inventory.exact_shapes if isinstance(inventory, ExtensionInventory) else
                            {name: [None] if name in inventory else [] for name in ExtensionInventory().exact_shapes}
                            if inventory is not None else None)
            payload = json.dumps([found, names, namespaces, exact_shapes], default=_json_default, ensure_ascii=False, separators=(',', ':'))
            if len(payload) > MAX_PAYLOAD:
                return
            self.connection.execute('INSERT OR REPLACE INTO assembly_metadata VALUES(?,?,?,?,?)',
                                    (*key, self._integrity(key, payload), payload))
            self.writes += 1
        except (sqlite3.Error, ValueError, TypeError, RecursionError, OverflowError, AttributeError, IndexError):
            # A cache failure never changes the fresh decoded metadata.
            pass

    def stats(self):
        return {'engine': self.engine, 'hits': self.hits, 'misses': self.misses, 'writes': self.writes}
