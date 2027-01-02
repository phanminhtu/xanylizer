"""Read public top-level type identities and base types from CLI metadata."""
from bisect import bisect_right
import hashlib
from functools import lru_cache
import mmap
import re
from pathlib import Path
import struct
import uuid

from project_evidence import pe_info


def valid_extension_namespace(namespace):
    """Exact ordinary CLR namespace; unsupported spellings fail closed."""
    return isinstance(namespace, str) and (namespace == '' or bool(
        re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*', namespace)))


class ExtensionInventory(set):
    """Backward-compatible name collector with optional exact namespace proof."""
    def __init__(self):
        super().__init__()
        self.namespaces = {}
        self.scope_complete = True
        self.exact_shapes = {'ToList': [], 'Cast': [], 'OfType': [], 'AsEnumerable': [], 'Field': [], 'Select': [], 'Where': [], 'GroupBy': [], 'First': [],
                             'FirstOrDefault': [], 'ToDictionary': [], 'Count': [], 'OrderBy': [], 'GetCustomAttribute': [], 'Any': [], 'ToArray': []}

    def record(self, name, namespace):
        self.add(name)
        if not name:
            self.scope_complete = False
        elif not valid_extension_namespace(namespace):
            # The method name itself is known. Do not lose unrelated
            # namespace proofs because this specific owner is uncertain.
            self.namespaces[name] = None
        elif name not in self.namespaces:
            self.namespaces[name] = {namespace}
        elif self.namespaces[name] is not None:
            self.namespaces[name].add(namespace)

    def namespace_map(self):
        if (not self.scope_complete or None in self or set(self.namespaces) != set(self) or
                any(scopes is not None and not scopes for scopes in self.namespaces.values())):
            return None
        return {name: None if scopes is None else tuple(sorted(scopes))
                for name, scopes in self.namespaces.items()}

    def merge(self, inventory):
        self.update(inventory)
        for name in self.exact_shapes:
            if isinstance(inventory, ExtensionInventory):
                self.exact_shapes[name].extend(inventory.exact_shapes[name])
            elif name in inventory:
                self.exact_shapes[name].append(None)
        scopes = inventory.namespace_map() if isinstance(inventory, ExtensionInventory) else None
        if scopes is None:
            self.scope_complete = False
        else:
            for name, namespaces in scopes.items():
                if namespaces is None:
                    self.record(name, None)
                else:
                    for namespace in namespaces:
                        self.record(name, namespace)


_NUMBER_READERS = {fmt: struct.Struct('<'+fmt).unpack_from for fmt in ('B','H','I','Q')}


def assembly_types(data, member_names=(), extension_methods=None, identity_requests=None, identity_hierarchy_names=(), identity_nominal_properties=False, identity_forwarders=False, identity_indexers=False, identity_qualifier_forwarders=False, identity_generic_properties=False, identity_generic_methods=False, identity_linq_extensions=False, identity_nested_methods=False, identity_generic_indexers=False, identity_discovery_names=None, identity_constructor_arity=False, identity_discovery_types=None, identity_constructor_enums=()):
    def number(fmt, offset):
        return _NUMBER_READERS[fmt](data, offset)[0]

    pe = number('I', 0x3c)
    sections, optional_size = number('H', pe + 6), number('H', pe + 20)
    optional = pe + 24
    directory = optional + (96 if number('H', optional) == 0x10b else 112)

    def offset(rva, size):
        for i in range(sections):
            row = optional + optional_size + i * 40
            virtual_size, virtual, raw_size, raw = struct.unpack_from('<IIII', data, row + 8)
            delta = rva - virtual
            if 0 <= delta < max(virtual_size, raw_size) and delta + size <= raw_size:
                result = raw + delta
                if result + size <= len(data):
                    return result
        raise ValueError('Unmapped CLI metadata RVA.')

    cli = offset(number('I', directory + 14 * 8), 16)
    rva, size = struct.unpack_from('<II', data, cli + 8)
    root = offset(rva, size)
    if data[root:root + 4] != b'BSJB':
        raise ValueError('Invalid CLI metadata.')
    cursor = root + 16 + number('I', root + 12)
    streams = number('H', cursor + 2)
    cursor += 4
    heaps = {}
    for _ in range(streams):
        start, length = struct.unpack_from('<II', data, cursor)
        end = data.find(b'\0', cursor + 8, min(cursor + 40, root + size))
        if end < 0 or start + length > size:
            raise ValueError('Invalid CLI stream.')
        name = data[cursor + 8:end].decode('ascii')
        heaps[name] = (root + start, length)
        cursor = (end + 4) & ~3
    table, table_size = heaps.get('#~', heaps.get('#-', (0, 0)))
    strings, strings_size = heaps.get('#Strings', (0, 0))
    blobs, blobs_size = heaps.get('#Blob', (0, 0))
    if not table or not strings or table_size < 24:
        raise ValueError('Missing CLI metadata streams.')
    flags = number('B', table + 6)
    valid = number('Q', table + 8)
    rows, cursor = [0] * 64, table + 24
    for i in range(64):
        if valid & (1 << i):
            rows[i] = number('I', cursor)
            cursor += 4
    string_size = 4 if flags & 1 else 2
    guid_size = 4 if flags & 2 else 2
    blob_size = 4 if flags & 4 else 2

    # Table row counts are fixed once the header is read. Reuse their
    # index widths and coded-index widths throughout this metadata parse.
    index = tuple(4 if count >= 65536 else 2 for count in rows).__getitem__

    @lru_cache(maxsize=None)
    def coded(bits, tables):
        return 4 if max(rows[t] for t in tables) >= (1 << (16 - bits)) else 2

    scope_size = coded(2, (0, 26, 35, 1))
    type_size = coded(2, (2, 1, 27))
    sizes = (2 + string_size + 3 * guid_size, scope_size + 2 * string_size,
             4 + 2 * string_size + type_size + index(4) + index(6),
             index(4), 2 + string_size + blob_size, index(6),
             8 + string_size + blob_size + index(8), index(8),
             4 + string_size, index(2) + type_size,
             coded(3, (2, 1, 26, 6, 27)) + string_size + blob_size,  # MemberRef
             2 + coded(2, (4, 8, 23)) + blob_size,
             coded(5, (6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17, 26, 27, 32, 35, 38, 39, 40, 42, 44, 43)) +
             coded(3, (6, 10)) + blob_size,
             coded(1, (4, 8)) + blob_size, 2 + coded(2, (2, 6, 32)) + blob_size,
             6 + index(2), 4 + index(4), blob_size,
             index(2) + index(20), index(20), 2 + string_size + type_size,
             index(2) + index(23), index(23), 2 + string_size + blob_size,
             2 + index(6) + coded(1, (20, 23)), index(2) + 2 * coded(1, (6, 10)),
             string_size, blob_size,  # TypeSpec
             2 + coded(1, (4, 6)) + string_size + index(26),  # ImplMap
             4 + index(4), 8, 4,  # FieldRVA, ENCLog, ENCMap
             16 + blob_size + 2 * string_size, 4, 12,  # Assembly, AssemblyProcessor, AssemblyOS
             12 + 2 * blob_size + 2 * string_size, 4 + index(35), 12 + index(35),  # AssemblyRef tables
             4 + string_size + blob_size,  # File
             8 + 2 * string_size + coded(2, (38, 35, 39)),  # ExportedType
             8 + string_size + coded(2, (38, 35, 39)),  # ManifestResource
             2 * index(2),  # NestedClass
             4 + coded(1, (2, 6)) + string_size,  # GenericParam
             coded(1, (6, 10)) + blob_size,  # MethodSpec
             index(42) + type_size)  # GenericParamConstraint
    offsets = []
    for i, width in enumerate(sizes):
        offsets.append(cursor)
        cursor += rows[i] * width
    if cursor > table + table_size:
        raise ValueError('Invalid CLI table sizes.')

    unpack_h, unpack_i = _NUMBER_READERS['H'], _NUMBER_READERS['I']

    def integer(at, width):
        return (unpack_h if width == 2 else unpack_i)(data, at)[0]

    @lru_cache(maxsize=None)
    def string(value):
        if not value:
            return ''
        if value >= strings_size:
            raise ValueError('Invalid CLI string index.')
        end = data.find(b'\0', strings + value, strings + strings_size)
        if end < 0:
            raise ValueError('Unterminated CLI string.')
        return data[strings + value:end].decode('utf-8')

    def qualified(at, skip):
        name = string(integer(at + skip, string_size))
        namespace = string(integer(at + skip + string_size, string_size))
        return (namespace + '.' if namespace else '') + name

    refs = [None] + [qualified(offsets[1] + i * sizes[1], scope_size) for i in range(rows[1])]
    definitions, definition_names, details = [None], [None], [None]
    for i in range(rows[2]):
        at = offsets[2] + i * sizes[2]
        flags = number('I', at)
        name = qualified(at, 4)
        base = integer(at + 4 + 2 * string_size, type_size)
        definitions.append(name)
        definition_names.append(string(integer(at + 4, string_size)))
        lists = at + 4 + 2 * string_size + type_size
        fields = integer(lists, index(4))
        methods = integer(lists + index(4), index(6))
        details.append((flags, base, fields, methods))

    nested_names = {}
    if 'op_Implicit' in member_names:
        # Preserve the full declared nested-name inventory, including
        # inaccessible names: absence proves that an external base cannot
        # hide an enclosing source type during lexical lookup.
        for i in range(rows[41]):
            at = offsets[41] + i * sizes[41]
            child = integer(at, index(2))
            parent = integer(at + index(2), index(2))
            if not (1 <= child < len(definitions) and 1 <= parent < len(definitions)):
                raise ValueError('Invalid CLI nested class row.')
            nested_names.setdefault(parent, set()).add(definition_names[child].split(chr(96))[0])

    def type_name(encoded):
        tag, row = encoded & 3, encoded >> 2
        table_rows = definitions if tag == 0 else refs if tag == 1 else ()
        return table_rows[row] if row < len(table_rows) else None

    def compressed(at, end):
        if at >= end:
            raise ValueError('Invalid CLI blob.')
        first = number('B', at)
        width = 1 if first < 0x80 else 2 if first < 0xc0 else 4 if first < 0xe0 else 0
        if not width or at + width > end:
            raise ValueError('Invalid CLI compressed integer.')
        value = first & (0x7f if width == 1 else 0x3f if width == 2 else 0x1f)
        for i in range(1, width):
            value = (value << 8) | number('B', at + i)
        return value, at + width

    if identity_discovery_names is not None and identity_requests != {}:
        raise ValueError("Declaration-name discovery cannot be combined with exact catalog requests.")
    if identity_requests is not None:
        # Opt-in declaration catalog only: independent of the active type
        # inventory and V2 reference resolver. Publish no source edges.
        if rows[32] != 1 or rows[0] != 1 or any(rows[t] for t in (3, 5, 7, 19, 22)) or any(
                not number('I', offsets[38] + r * sizes[38]) & 1 for r in range(rows[38])):
            raise ValueError('Unsupported assembly/member lists in external catalog.')
        if rows[6] >= 1 << 24 or rows[23] >= 1 << 24 or rows[2] >= 1 << 24:
            raise ValueError("Member token table overflow.")
        assembly_at = offsets[32]
        major, minor, build, revision = struct.unpack_from('<HHHH', data, assembly_at + 4)
        assembly_flags = number('I', assembly_at + 12)
        key_index = integer(assembly_at + 16, blob_size)
        assembly_name = string(integer(assembly_at + 16 + blob_size, string_size))
        culture = string(integer(assembly_at + 16 + blob_size + string_size, string_size))
        if (not re.fullmatch(r'[A-Za-z0-9_.-]+', assembly_name) or
                culture and not re.fullmatch(r'[A-Za-z0-9_-]+', culture) or
                bool(key_index) != bool(assembly_flags & 1)):
            raise ValueError('Invalid assembly identity.')
        token = None
        if key_index:
            if not blobs or key_index >= blobs_size:
                raise ValueError('Invalid assembly key.')
            length, start = compressed(blobs + key_index, blobs + blobs_size)
            if length <= 0 or start + length > blobs + blobs_size:
                raise ValueError('Invalid assembly key.')
            token = hashlib.sha1(data[start:start + length]).digest()[-8:][::-1].hex()
        guids, guid_length = heaps.get('#GUID', (0, 0))
        module_at = offsets[0]
        mvid_index = integer(module_at + 2 + string_size, guid_size)
        mvid_offset = (mvid_index - 1) * 16
        if not guids or not mvid_index or mvid_offset + 16 > guid_length:
            raise ValueError('Missing module identity.')
        module_mvid = str(uuid.UUID(bytes_le=bytes(data[guids + mvid_offset:guids + mvid_offset + 16])))
        if module_mvid == '00000000-0000-0000-0000-000000000000':
            raise ValueError('Invalid module identity.')
        identity = {'name': assembly_name, 'version': f'{major}.{minor}.{build}.{revision}',
                    'culture': culture or 'neutral', 'public_key_token': token,
                    'flags': assembly_flags, 'module_mvid': module_mvid}
        # No nominal TypeDefOrRef guessing: only exact ECMA intrinsic
        # signature elements. Reject custom modifiers, arrays, ref and generic.
        primitive = {1: 'System.Void', 2: 'System.Boolean', 3: 'System.Char', 4: 'System.SByte',
                     5: 'System.Byte', 6: 'System.Int16', 7: 'System.UInt16', 8: 'System.Int32',
                     9: 'System.UInt32', 10: 'System.Int64', 11: 'System.UInt64', 12: 'System.Single',
                     13: 'System.Double', 14: 'System.String', 24: 'System.IntPtr', 25: 'System.UIntPtr',
                     28: 'System.Object'}

        def signature(blob_index, conventions, allow_nominal=False, self_owner_row=None, owner_slot_arity=None):
            if not blobs or not 0 < blob_index < blobs_size:
                return None
            length, start = compressed(blobs + blob_index, blobs + blobs_size)
            end = start + length
            if end > blobs + blobs_size or start >= end or number('B', start) not in conventions:
                return None
            convention = number('B', start)
            count, start = compressed(start + 1, end)
            if not 0 <= count <= 32:
                return None
            values = []
            for _ in range(count + 1):
                if start >= end:
                    return None
                tag = number('B', start)
                start += 1
                if tag in primitive:
                    values.append(primitive[tag])
                elif owner_slot_arity is not None and tag == 0x13:
                    slot, start = compressed(start, end)
                    if not 0 <= slot < owner_slot_arity:
                        return None
                    values.append('!' + str(slot))
                elif allow_nominal and tag in (0x11, 0x12):
                    encoded, start = compressed(start, end)
                    nominal = exact_nominal_signature_type(encoded)
                    if not nominal:
                        return None
                    values.append({**nominal, 'value_type': tag == 0x11})
                elif self_owner_row is not None and tag in (0x11, 0x12):
                    encoded, start = compressed(start, end)
                    # Only the declaring TypeDef itself, never an identically
                    # spelled TypeRef, generic instance, array or other nominal
                    # type. Reuse the exact CLI identity decoder.
                    nominal = exact_type_identity(encoded)
                    if (encoded != self_owner_row << 2 or not nominal or
                            not nominal['same_module'] or nominal['owner'] in primitive.values() or
                            self_owner_kind(self_owner_row) != ('struct' if tag == 0x11 else 'class')):
                        return None
                    values.append(nominal['owner'])
                else:
                    return None
            if start != end or 'System.Void' in values[1:]:
                return None
            return convention, values[0], tuple(values[1:])

        methods_start = [d[3] for d in details[1:]]
        fields_start = [d[2] for d in details[1:]]
        if (methods_start != sorted(methods_start) or fields_start != sorted(fields_start) or
                not methods_start or methods_start[0] != 1 or fields_start[0] != 1 or
                any(not 1 <= m <= rows[6] + 1 for m in methods_start) or
                any(not 1 <= f <= rows[4] + 1 for f in fields_start)):
            raise ValueError('Invalid member list.')
        generic_types, generic_methods = set(), set()
        generic_type_slots = {}
        for j in range(rows[42]):
            at = offsets[42] + j * sizes[42]
            owner = integer(at + 4, coded(1, (2, 6)))
            row, tag = owner >> 1, owner & 1
            if not 1 <= row <= rows[6 if tag else 2]:
                raise ValueError('Invalid generic owner.')
            (generic_methods if tag else generic_types).add(row)
            if (identity_generic_properties or identity_generic_methods or identity_generic_indexers) and not tag:
                generic_type_slots.setdefault(row, []).append((number('H', at), number('H', at + 2), j + 1))
        constrained_generic_parameters = set()
        if identity_generic_properties or identity_generic_methods or identity_generic_indexers:
            for j in range(rows[44]):
                at = offsets[44] + j * sizes[44]
                parameter = integer(at, index(42))
                if not 1 <= parameter <= rows[42]:
                    raise ValueError('Invalid generic parameter constraint owner.')
                constrained_generic_parameters.add(parameter)
        nested, nested_children, nested_parent = {}, set(), {}
        for j in range(rows[41]):
            at = offsets[41] + j * sizes[41]
            child, parent = integer(at, index(2)), integer(at + index(2), index(2))
            if not 1 <= child <= rows[2] or not 1 <= parent <= rows[2] or child == parent or child in nested_children:
                raise ValueError('Invalid nested owner.')
            nested_children.add(child)
            nested_parent[child] = parent
            nested.setdefault(parent, set()).add(definition_names[child])
        # Keep exact forwarded names as blockers, not declarations.
        forwarded = {qualified(offsets[39] + j * sizes[39], 8) for j in range(rows[39])}
        maps = {}
        for table_id, member_table in ((21, 23), (18, 20)):
            entries = [(integer(offsets[table_id] + j * sizes[table_id], index(2)),
                        integer(offsets[table_id] + j * sizes[table_id] + index(2), index(member_table)))
                       for j in range(rows[table_id])]
            if (len({o for o, _ in entries}) != len(entries) or
                    any(not 1 <= o <= rows[2] or not 1 <= start <= rows[member_table] + 1
                        for o, start in entries) or
                    any(a[1] > b[1] for a, b in zip(entries, entries[1:])) or
                    (rows[member_table] and (not entries or entries[0][1] != 1))):
                raise ValueError('Invalid property/event map.')
            maps[member_table] = {o: (start, entries[j + 1][1] if j + 1 < len(entries)
                                       else rows[member_table] + 1) for j, (o, start) in enumerate(entries)}
        semantics, associated_methods = {}, {}
        for j in range(rows[24]):
            at = offsets[24] + j * sizes[24]
            flag, method = number('H', at), integer(at + 2, index(6))
            association = integer(at + 2 + index(6), coded(1, (20, 23)))
            prop, tag = association >> 1, association & 1
            if not 1 <= prop <= rows[23 if tag else 20] or not 1 <= method <= rows[6]:
                raise ValueError('Invalid associated accessor.')
            associated_methods[method] = associated_methods.get(method, 0) + 1
            if tag:
                semantics.setdefault(prop, {}).setdefault(flag, []).append(method)

        def self_owner_kind(o):
            flags, base, _, _ = details[o]
            if (flags & 7 != 1 or flags & 0x20 or o in generic_types or o in nested_children or
                    not exact_type_identity(base)):
                return None
            base_name = type_name(base)
            if base_name == 'System.Enum':
                return None
            return 'struct' if base_name == 'System.ValueType' else 'class'

        def method_row(row, accessor=False, self_owner_row=None):
            at = offsets[6] + (row - 1) * sizes[6]
            flags = number('H', at + 6)
            name = string(integer(at + 8, string_size))
            if (row in generic_methods or bool(flags & 0x800) != accessor or
                    associated_methods.get(row, 0) != (1 if accessor else 0)):
                return None
            static = bool(flags & 0x10)
            sig = signature(integer(at + 8 + string_size, blob_size), {0 if static else 0x20},
                            allow_nominal=identity_nominal_properties and accessor,
                            self_owner_row=self_owner_row if not accessor else None)
            if sig is None or (self_owner_row is not None and not static and
                               sig[1] == definitions[self_owner_row] and sig[1] not in primitive.values()):
                return None
            return name, flags, static, sig[1], sig[2]

        def constructor_signature(row):
            # Exact instance constructor MethodDef; only simple top-level
            # nominal formals are retained as *non-scalar competitors*.
            # No nominal conversion is ever inferred from this catalog.
            at = offsets[6] + (row - 1) * sizes[6]
            flags = number('H', at + 6)
            if (flags & ~0x80 != 0x1806 or number('H', at + 4) != 0 or
                    row in generic_methods or associated_methods.get(row, 0)):
                return None
            blob_index = integer(at + 8 + string_size, blob_size)
            if not blobs or not 0 < blob_index < blobs_size:
                return None
            length, start = compressed(blobs + blob_index, blobs + blobs_size)
            end = start + length
            if end > blobs + blobs_size or start >= end or number('B', start) != 0x20:
                return None
            count, start = compressed(start + 1, end)
            if not 0 <= count <= 32 or start >= end or number('B', start) != 1:
                return None
            start += 1
            arguments, nominal, enum_formals = [], [], []
            for i in range(count):
                if start >= end:
                    return None
                element = number('B', start)
                start += 1
                value = primitive.get(element)
                if value is not None and value != 'System.Void':
                    arguments.append(value)
                    continue
                if element not in (0x11, 0x12):  # VALUETYPE or CLASS
                    return None
                encoded, start = compressed(start, end)
                tag, type_row = encoded & 3, encoded >> 2
                value = type_name(encoded)
                if (not value or value in primitive.values() or
                        not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', value, re.ASCII)):
                    return None
                if tag == 0:
                    if (not 1 <= type_row <= rows[2] or details[type_row][0] & 7 != 1 or
                            type_row in generic_types):
                        return None
                elif tag == 1:
                    if not 1 <= type_row <= rows[1]:
                        return None
                    scope = integer(offsets[1] + (type_row - 1) * sizes[1], scope_size)
                    # A top-level TypeRef must have a real module/assembly
                    # scope, not a nested TypeRef or unsupported ModuleRef.
                    scope_tag, scope_row = scope & 3, scope >> 2
                    if not (scope_tag == 0 and scope_row == 1 or
                            scope_tag == 2 and 1 <= scope_row <= rows[35]):
                        return None
                else:
                    return None
                arguments.append(value)
                nominal.append(i)
                if element==0x11 and value in identity_constructor_enums:
                    descriptor=exact_type_identity(encoded)
                    if descriptor:
                        enum_formals.append((i,{**descriptor,'value_type':True}))
            if start != end:
                return None
            return tuple(arguments), tuple(nominal), tuple(enum_formals)

        def required_parameters(row, count):
            # Keep declaration identity even when invocation applicability
            # is unsupported. Exact fixed scalar formals require a complete
            # Param list with no optional/default/ref flags.
            at = offsets[6] + (row - 1) * sizes[6]
            start = integer(at + 8 + string_size + blob_size, index(8))
            end = (integer(at + sizes[6] + 8 + string_size + blob_size, index(8))
                   if row < rows[6] else rows[8] + 1)
            if not 1 <= start <= end <= rows[8] + 1:
                return False
            seen = set()
            for param in range(start, end):
                entry = offsets[8] + (param - 1) * sizes[8]
                flags, sequence = number('H', entry), number('H', entry + 2)
                if sequence > count or sequence in seen or sequence and flags:
                    return False
                seen.add(sequence)
            return seen - {0} == set(range(1, count + 1))

        constructor_parameter_attributes = None
        def fixed_constructor_arity(row, list_generic=False):
            """Exact number of required ordinary formals, even if their
            identity or accessibility is unsupported. Never a target row."""
            at = offsets[6] + (row - 1) * sizes[6]
            flags = number('H', at + 6)
            if (flags & ~0x87 != 0x1800 or not 1 <= flags & 7 <= 6 or
                    number('H', at + 4) != 0 or row in generic_methods or associated_methods.get(row, 0)):
                return None
            blob_index = integer(at + 8 + string_size, blob_size)
            if not blobs or not 0 < blob_index < blobs_size:
                return None
            length, cursor = compressed(blobs + blob_index, blobs + blobs_size)
            end = cursor + length
            if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x20:
                return None
            count, cursor = compressed(cursor + 1, end)
            if not 0 <= count <= 32 or cursor >= end or number('B', cursor) != 1:
                return None
            cursor += 1
            for _ in range(count):
                if cursor >= end:
                    return None
                element = number('B', cursor)
                cursor += 1
                if element == 0x10:  # BYREF is still one required argument.
                    if cursor >= end:
                        return None
                    element = number('B', cursor)
                    cursor += 1
                if element in primitive and element != 1:
                    continue
                if list_generic and element == 0x15:
                    # Only List<T>'s known ordinary IEnumerable<T> signature.
                    # Keep solely as an arity blocker; never expose a generic
                    # nominal constructor target or infer its conversions.
                    if cursor >= end or number('B', cursor) != 0x12:
                        return None
                    encoded, cursor = compressed(cursor + 1, end)
                    if type_name(encoded) != 'System.Collections.Generic.IEnumerable`1':
                        return None
                    argc, cursor = compressed(cursor, end)
                    if argc != 1 or cursor >= end or number('B', cursor) != 0x13:
                        return None
                    slot, cursor = compressed(cursor + 1, end)
                    if slot != 0:
                        return None
                    continue
                if element not in (0x11, 0x12):
                    return None  # no params array, custom modifier or opaque shape
                encoded, cursor = compressed(cursor, end)
                tag, index_ = encoded & 3, encoded >> 2
                if not (tag in (0, 1) and 1 <= index_ <= rows[2 if tag == 0 else 1] and type_name(encoded)):
                    return None
            if cursor != end or not required_parameters(row, count):
                return None
            # C# 13 params collections may be nominal, not arrays. Do not
            # infer an unfamiliar parameter custom attribute's applicability.
            if count:
                nonlocal constructor_parameter_attributes
                if constructor_parameter_attributes is None:
                    width = coded(5, (6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17, 26, 27, 32, 35, 38, 39, 40, 42, 44, 43))
                    constructor_parameter_attributes = set()
                    for index_ in range(rows[12]):
                        parent = integer(offsets[12] + index_ * sizes[12], width)
                        if parent & 31 == 4:
                            constructor_parameter_attributes.add(parent >> 5)
                start = integer(at + 8 + string_size + blob_size, index(8))
                limit = (integer(at + sizes[6] + 8 + string_size + blob_size, index(8))
                         if row < rows[6] else rows[8] + 1)
                if any(param in constructor_parameter_attributes and
                       number('H', offsets[8] + (param - 1) * sizes[8] + 2)
                       for param in range(start, limit)):
                    return None
            return count

        def assembly_reference(row):
            if not 1 <= row <= rows[35]:
                return None
            at = offsets[35] + (row - 1) * sizes[35]
            version = '.'.join(str(v) for v in struct.unpack_from('<HHHH', data, at))
            flags = number('I', at + 8)
            if flags & 0x300:  # retargetable / Windows Runtime: no exact binding proof
                return None
            key = integer(at + 12, blob_size)
            name = string(integer(at + 12 + blob_size, string_size))
            culture = string(integer(at + 12 + blob_size + string_size, string_size))
            if not re.fullmatch(r'[A-Za-z0-9_.-]+', name) or culture and not re.fullmatch(r'[A-Za-z0-9_-]+', culture):
                return None
            token = None
            if key:
                if not blobs or not 0 < key < blobs_size:
                    return None
                length, start = compressed(blobs + key, blobs + blobs_size)
                if not length or start + length > blobs + blobs_size:
                    return None
                value = bytes(data[start:start + length])
                if flags & 1:
                    token = hashlib.sha1(value).digest()[-8:][::-1].hex()
                elif length == 8:
                    token = value.hex()
                else:
                    return None
            elif flags & 1:
                return None
            return {'name': name, 'version': version, 'culture': culture or 'neutral',
                    'public_key_token': token, 'flags': flags}
        def exact_type_identity(encoded):
            tag, row = encoded & 3, encoded >> 2
            name = type_name(encoded)
            if not name or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', name):
                return None
            if tag == 0 and 1 <= row <= rows[2] and row not in nested_children:
                return {'owner': name, 'assembly': identity, 'same_module': True}
            if tag != 1 or not 1 <= row <= rows[1]:
                return None
            at = offsets[1] + (row - 1) * sizes[1]
            scope = integer(at, scope_size)
            if scope & 3 != 2: # only explicit AssemblyRef top-level TypeRef
                return None
            assembly = assembly_reference(scope >> 2)
            return {'owner': name, 'assembly': assembly, 'same_module': False} if assembly else None

        def nested_typedef_name(row):
            """Canonical public-nongeneric nested TypeDef path, with exact parents."""
            seen, parts, parents = set(), [], []
            current = row
            while current in nested_parent:
                if current in seen or len(seen) >= 16:
                    return None
                seen.add(current)
                name = definition_names[current]
                if (not re.fullmatch(r'[A-Za-z_]\w*', name, re.ASCII) or
                        definitions[current] != name or current in generic_types):
                    return None
                parts.append(name)
                current = nested_parent[current]
                parents.append(current)
            root = definitions[current]
            if (not parts or current in generic_types or
                    not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', root, re.ASCII)):
                return None
            public = details[current][0] & 7 == 1 and all(
                details[child][0] & 7 == 2 for child in seen)
            return root + '+' + '+'.join(reversed(parts)), tuple(reversed(parents)), public

        def exact_nominal_signature_type(encoded):
            direct = exact_type_identity(encoded)
            if direct is not None:
                return direct
            if not identity_nominal_properties:
                return None
            tag, row = encoded & 3, encoded >> 2
            if tag == 0 and row in nested_parent:
                nested_identity = nested_typedef_name(row)
                if not nested_identity or not nested_identity[2]:
                    return None
                name, parents, _ = nested_identity
                return {'owner': name, 'assembly': identity, 'same_module': True,
                        'nested_token': 0x02000000 | row,
                        'enclosing_tokens': [0x02000000 | p for p in parents]}
            if tag != 1 or not 1 <= row <= rows[1]:
                return None
            # A nested TypeRef is scoped by another TypeRef, ultimately
            # a top-level AssemblyRef. Namespace must be empty on each
            # nested component; no ModuleRef or generic scope guessing.
            parts, seen = [], set()
            while row not in seen and len(seen) < 16:
                seen.add(row)
                at = offsets[1] + (row - 1) * sizes[1]
                scope = integer(at, scope_size)
                scope_tag, scope_row = scope & 3, scope >> 2
                if scope_tag == 2:
                    assembly = assembly_reference(scope_row)
                    root = refs[row]
                    if (not parts or not assembly or
                            not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', root, re.ASCII)):
                        return None
                    return {'owner': root + '+' + '+'.join(reversed(parts)),
                            'assembly': assembly, 'same_module': False}
                if scope_tag != 3 or not 1 <= scope_row <= rows[1]:
                    return None
                name = string(integer(at + scope_size, string_size))
                namespace = string(integer(at + scope_size + string_size, string_size))
                if namespace or not re.fullmatch(r'[A-Za-z_]\w*', name, re.ASCII):
                    return None
                parts.append(name)
                row = scope_row
            return None
        def exact_linq_group(o, method_rows, all_named_methods, operation):
            # Bounded standard framework declaration family. Decode raw
            # MethodDef MVARs, closed constructed signature and exact legacy
            # ExtensionAttribute; no generic signature guessed from names.
            if operation not in ('Where','Select'):
                return None
            arity = 1 if operation=='Where' else 2
            framework = {('mscorlib','b77a5c561934e089'), ('System.Core','b77a5c561934e089'),
                         ('System.Runtime','b03f5f7f11d50a3a'), ('System.Linq','b03f5f7f11d50a3a'),
                         ('netstandard','cc7b13ffcd2ddd51')}
            if ((identity['name'],identity['public_key_token']) not in
                    {('System.Core','b77a5c561934e089'),('System.Linq','b03f5f7f11d50a3a')} or
                    o in nested_children or details[o][0]&0x181!=0x181 or o in generic_types or
                    len(method_rows)!=2 or method_rows!=all_named_methods):
                return None

            def nominal(encoded):
                tag, tr = encoded & 3, encoded >> 2
                value=type_name(encoded)
                if tag==0 and 1<=tr<=rows[2] and tr not in nested_children:
                    scope=identity
                elif tag==1 and 1<=tr<=rows[1]:
                    at=offsets[1]+(tr-1)*sizes[1]
                    value_scope=integer(at,scope_size)
                    scope=assembly_reference(value_scope>>2) if value_scope&3==2 else None
                else:
                    return None
                if not scope or (scope['name'],scope['public_key_token']) not in framework or scope['culture']!='neutral':
                    return None
                return value

            def blob_bytes(index):
                if not blobs or not 0<index<blobs_size:
                    return None
                length,start=compressed(blobs+index,blobs+blobs_size)
                return (start,start+length) if start+length<=blobs+blobs_size else None

            def extension_marker(row):
                parents=(6,4,1,2,8,9,10,0,14,23,20,17,26,27,32,35,38,39,40,42,44,43)
                pw,cw,mw=coded(5,parents),coded(3,(6,10)),coded(3,(2,1,26,6,27))
                count=0
                for i in range(rows[12]):
                    a=offsets[12]+i*sizes[12]
                    if integer(a,pw)!=row<<5:
                        continue
                    ctor=integer(a+pw,cw)
                    cr,ct=ctor>>3,ctor&7
                    if ct==3 and 1<=cr<=rows[10]:
                        x=offsets[10]+(cr-1)*sizes[10]
                        parent=integer(x,mw)
                        pt,pr=parent&7,parent>>3
                        if pt not in (0,1):
                            return False
                        encoded=pr<<2|pt
                        name=string(integer(x+mw,string_size))
                        sig=integer(x+mw+string_size,blob_size)
                    elif ct==2 and 1<=cr<=rows[6]:
                        encoded=bisect_right(methods_start,cr)<<2
                        x=offsets[6]+(cr-1)*sizes[6]
                        name=string(integer(x+8,string_size))
                        sig=integer(x+8+string_size,blob_size)
                    else:
                        return False
                    parsed=type_name(encoded)
                    if not parsed:
                        return False
                    if parsed!='System.Runtime.CompilerServices.ExtensionAttribute':
                        continue
                    sig_bounds=blob_bytes(sig)
                    attr_bounds=blob_bytes(integer(a+pw+cw,blob_size))
                    if (nominal(encoded)!=parsed or name!='.ctor' or not sig_bounds or
                            bytes(data[sig_bounds[0]:sig_bounds[1]])!=b'\x20\x00\x01' or not attr_bounds or
                            bytes(data[attr_bounds[0]:attr_bounds[1]])!=b'\x01\x00\x00\x00'):
                        return False
                    count+=1
                return count==1

            def decode(row):
                at=offsets[6]+(row-1)*sizes[6]
                if (number('H',at+6)&0x817!=0x16 or number('H',at+4)!=0 or
                        associated_methods.get(row) or not required_parameters(row,2) or
                        not extension_marker(row)):
                    return None
                slots=[]
                for i in range(rows[42]):
                    a=offsets[42]+i*sizes[42]
                    if integer(a+4,coded(1,(2,6)))==(row<<1|1):
                        slots.append((number('H',a),number('H',a+2),i+1))
                if (len(slots)!=arity or sorted(slot[:2] for slot in slots)!=[(i,0) for i in range(arity)] or any(
                        integer(offsets[44]+i*sizes[44],index(42)) in {slot[2] for slot in slots}
                        for i in range(rows[44]))):
                    return None
                bounds=blob_bytes(integer(at+8+string_size,blob_size))
                if not bounds:
                    return None
                cursor,end=bounds
                if cursor+3>end or bytes(data[cursor:cursor+3])!=bytes((0x10,arity,2)):
                    return None
                cursor+=3
                def read_type(depth=0):
                    nonlocal cursor
                    if cursor>=end or depth>2:
                        return None
                    tag=number('B',cursor);cursor+=1
                    if tag in (2,8):
                        return 'System.Boolean' if tag==2 else 'System.Int32'
                    if tag==0x1e:
                        slot,cursor=compressed(cursor,end)
                        return chr(96)*2+str(slot) if 0<=slot<arity else None
                    if tag!=0x15 or cursor>=end or number('B',cursor)!=0x12:
                        return None
                    encoded,cursor=compressed(cursor+1,end)
                    owner=nominal(encoded)
                    n,cursor=compressed(cursor,end)
                    allowed={'System.Collections.Generic.IEnumerable'+chr(96)+'1':1,
                             'System.Func'+chr(96)+'2':2,'System.Func'+chr(96)+'3':3}
                    if owner not in allowed or n!=allowed[owner]:
                        return None
                    args=[read_type(depth+1) for _ in range(n)]
                    return owner.rsplit(chr(96),1)[0]+'{'+','.join(args)+'}' if all(args) else None
                result,source,selector=(read_type() for _ in range(3))
                slot=chr(96)*2+'0'
                sequence='System.Collections.Generic.IEnumerable{'+slot+'}'
                projected='System.Boolean' if operation=='Where' else chr(96)*2+'1'
                result_sequence=sequence if operation=='Where' else 'System.Collections.Generic.IEnumerable{'+projected+'}'
                selectors={'System.Func{'+slot+','+projected+'}':1,
                           'System.Func{'+slot+',System.Int32,'+projected+'}':2}
                if cursor!=end or result!=result_sequence or source!=sequence or selector not in selectors:
                    return None
                marker='predicate_arity' if operation=='Where' else 'projection_arity'
                return {'kind':'method','name':operation,'static':True,'return_type':result,
                        'parameter_types':[source,selector],'required_parameters':True,
                        'metadata_token':0x06000000|row,'linq_extension':True,'generic_arity':arity,
                        marker:selectors[selector]}

            members=[decode(row) for row in method_rows]
            marker='predicate_arity' if operation=='Where' else 'projection_arity'
            return members if all(members) and {m[marker] for m in members}=={1,2} else None

        def exact_default_member(o, name):
            # C# element access is a default-member lookup, not an arbitrary
            # property named Item. Prove the actual declared CLR attribute,
            # its exact string constructor and serialized single argument.
            parent_tables = (6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17, 26, 27, 32, 35, 38, 39, 40, 42, 44, 43)
            parent_width = coded(5, parent_tables)
            ctor_width = coded(3, (6, 10))
            member_ref_width = coded(3, (2, 1, 26, 6, 27))
            found = 0
            for r in range(rows[12]):
                at = offsets[12] + r * sizes[12]
                if integer(at, parent_width) != (o << 5 | 3):
                    continue
                ctor = integer(at + parent_width, ctor_width)
                ctor_row, tag = ctor >> 3, ctor & 7
                descriptor = None
                if tag == 3 and 1 <= ctor_row <= rows[10]:
                    local = offsets[10] + (ctor_row - 1) * sizes[10]
                    parent = integer(local, member_ref_width)
                    ptag, prow = parent & 7, parent >> 3
                    if ptag not in (0, 1):
                        return False
                    descriptor = exact_type_identity(prow << 2 | ptag)
                    member_name = string(integer(local + member_ref_width, string_size))
                    sig_index = integer(local + member_ref_width + string_size, blob_size)
                elif tag == 2 and 1 <= ctor_row <= rows[6]:
                    # MethodDef owner is known from the complete method lists.
                    from bisect import bisect_right
                    owner_row = bisect_right(methods_start, ctor_row)
                    if not 1 <= owner_row <= rows[2]:
                        return False
                    descriptor = exact_type_identity(owner_row << 2)
                    local = offsets[6] + (ctor_row - 1) * sizes[6]
                    member_name = string(integer(local + 8, string_size))
                    sig_index = integer(local + 8 + string_size, blob_size)
                else:
                    return False
                if not descriptor:
                    # Other top-level or nested attribute names cannot be
                    # our exact default-member type; unresolved identity
                    # itself is not evidence of absence.
                    return False
                if descriptor['owner'] != 'System.Reflection.DefaultMemberAttribute':
                    continue
                assembly = descriptor['assembly']
                if (assembly['name'], assembly['public_key_token']) not in (
                        ('mscorlib', 'b77a5c561934e089'), ('System.Runtime', 'b03f5f7f11d50a3a'),
                        ('netstandard', 'cc7b13ffcd2ddd51')):
                    return False
                if (member_name != '.ctor' or
                        signature(sig_index, {0x20}) != (0x20, 'System.Void', ('System.String',))):
                    return False
                value_index = integer(at + parent_width + ctor_width, blob_size)
                if not blobs or not 0 < value_index < blobs_size:
                    return False
                length, start = compressed(blobs + value_index, blobs + blobs_size)
                end = start + length
                encoded = name.encode('ascii')
                if end > blobs + blobs_size or not 0 < len(encoded) < 128 or bytes(data[start:end]) != (
                        b'\x01\x00' + bytes([len(encoded)]) + encoded + b'\x00\x00'):
                    return False
                found += 1
            return found == 1

        def exact_indexer_group(o, owner, name, props, method_start, end_methods, accessor_names, generic_arity=None):
            if not props or not exact_default_member(o, name):
                return None
            members, signatures, claimed = [], set(), set()
            for prop in props:
                at = offsets[23] + (prop - 1) * sizes[23]
                if number('H', at) != 0:
                    return None
                sig = signature(integer(at + 2 + string_size, blob_size), {0x28}, allow_nominal=generic_arity is None, owner_slot_arity=generic_arity)
                accessors = semantics.get(prop, {})
                if (not sig or sig[1] == 'System.Void' or not sig[2] or
                        set(accessors) not in ({2}, {1, 2}) or any(len(v) != 1 for v in accessors.values()) or
                        any(not method_start <= v[0] < end_methods for v in accessors.values())):
                    return None
                result, args = sig[1:]
                if isinstance(result, dict) and not identity_nominal_properties:
                    return None
                nominal = [i for i, value in enumerate(args) if isinstance(value, dict)]
                if any(args[i]['owner'] in primitive.values() or '+' in args[i]['owner'] for i in nominal):
                    return None
                names = tuple(value['owner'] if isinstance(value, dict) else value for value in args)
                if names in signatures:
                    return None
                signatures.add(names)
                getter = accessors[2][0]
                setter = accessors.get(1, [None])[0]
                def accessor(row, prefix, expected_result, expected_args):
                    at = offsets[6] + (row - 1) * sizes[6]
                    flags = number('H', at + 6)
                    if (row in generic_methods or flags & 0x10 or not flags & 0x800 or
                            associated_methods.get(row, 0) != 1 or row in claimed or
                            string(integer(at + 8, string_size)) != prefix + name or
                            signature(integer(at + 8 + string_size, blob_size), {0x20}, allow_nominal=generic_arity is None, owner_slot_arity=generic_arity)
                            != (0x20, expected_result, expected_args) or
                            not required_parameters(row, len(expected_args))):
                        return None
                    claimed.add(row)
                    return flags
                getter_flags = accessor(getter, 'get_', result, args)
                # Exact non-public ordinary getters are competitors only.
                # Generic indexer visibility behavior remains unchanged.
                if (getter_flags is None or not 1 <= (getter_flags & 7) <= 6 or
                        generic_arity is not None and getter_flags & 7 != 6):
                    return None
                setter_public = None
                if setter is not None:
                    setter_flags = accessor(setter, 'set_', 'System.Void', args + (result,))
                    if setter_flags is None:
                        return None
                    setter_public = setter_flags & 7 == 6
                member = {'kind':'property','name':name,'static':False,
                          'return_type':result['owner'] if isinstance(result,dict) else result,
                          'parameter_types':list(names),'nominal_parameters':nominal,
                          'indexer':True,'required_parameters':True,
                          'metadata_token':0x17000000 | prop,'getter_token':0x06000000 | getter,
                          'setter_token':(0x06000000 | setter) if setter is not None else None,
                          'setter_public':setter_public}
                if getter_flags & 7 != 6:
                    member['getter_public'] = False
                if generic_arity is not None:
                    # Exact indexed property identity on the owner TypeDef;
                    # original VAR parameter/return slots are preserved.
                    # No nominal/open/generic method substitutions here.
                    member.update(generic_indexer=True,generic_owner_arity=generic_arity,
                                  declaring_type_token=0x02000000 | o,
                                  owner_parameter_slots=[int(v[1:]) if v.startswith('!') else None for v in names],
                                  owner_return_slot=int(result[1:]) if result.startswith('!') else None)
                if isinstance(result,dict):
                    member['nominal_return'] = result
                members.append(member)
            if claimed != set(accessor_names):
                return None
            return members

        enum_constant_fields=None
        def exact_enum_members(o):
            nonlocal enum_constant_fields
            if enum_constant_fields is None:
                enum_constant_fields={}
                width=coded(2,(4,8,23))
                for j in range(rows[11]):
                    at=offsets[11]+j*sizes[11]
                    parent=integer(at+2,width)
                    if parent&3!=0:
                        continue
                    field=parent>>2
                    if not 1<=field<=rows[4]:
                        return None
                    code=number('B',at)
                    enum_constant_fields[field]=code if field not in enum_constant_fields else None
            start=details[o][2]
            limit=details[o+1][2] if o+1<len(details) else rows[4]+1
            result=[]; names=set()
            for row in range(start,limit):
                at=offsets[4]+(row-1)*sizes[4]
                flags=number('H',at)
                name=string(integer(at+2,string_size))
                if name in names:
                    return None
                names.add(name)
                if flags!=0x8056:  # public static literal HasDefault
                    continue
                if not re.fullmatch(r'[A-Za-z_]\w*',name,re.ASCII) or enum_constant_fields.get(row) not in range(4,12):
                    return None
                blob_index=integer(at+2+string_size,blob_size)
                if not blobs or not 0<blob_index<blobs_size:
                    return None
                length,cursor=compressed(blobs+blob_index,blobs+blobs_size)
                end=cursor+length
                if end>blobs+blobs_size or length<3 or bytes(data[cursor:cursor+2])!=b'\x06\x11':
                    return None
                encoded,cursor=compressed(cursor+2,end)
                if cursor!=end or encoded!=(o<<2):
                    return None
                result.append({'Name':name,'MetadataToken':0x04000000|row})
            return sorted(result,key=lambda v:v['MetadataToken']) if result else None

        output = {'assembly': identity, 'defined': {}, 'forwarded': sorted(forwarded & set(identity_requests))}
        if identity_discovery_names is not None:
            # Declaration-name candidates only, never a bound reference or
            # a completeness claim. The ordinary exact catalog must still
            # account for every overload and accessor for each chosen group.
            names = frozenset(identity_discovery_names)
            found = {}
            type_names = frozenset(identity_discovery_types or ())
            discovered_types = set()
            for o in range(1, len(definitions)):
                owner = definitions[o]
                flags, _, _, method_start = details[o]
                if (o in nested_children or o in generic_types or flags & 7 != 1 or
                        not owner or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', owner, re.ASCII)):
                    continue
                if owner in type_names:
                    discovered_types.add(owner)
                end_methods = details[o+1][3] if o+1 < len(details) else rows[6]+1
                direct = set()
                for row in range(method_start, end_methods):
                    at = offsets[6] + (row-1)*sizes[6]
                    name = string(integer(at+8, string_size))
                    if name in names and number('H', at+6) & 7 == 6:
                        direct.add(name)
                # Include properties only when at least one getter or setter
                # is public. Exact catalog validation remains independent.
                for row in range(*maps[23].get(o,(0,0))):
                    at = offsets[23] + (row-1)*sizes[23]
                    name = string(integer(at+2, string_size))
                    if name in names and any(
                            number('H', offsets[6] + (m-1)*sizes[6] + 6) & 7 == 6
                            for group in semantics.get(row, {}).values() for m in group):
                        direct.add(name)
                if direct:
                    found.setdefault(owner, set()).update(direct)
            output['discovered'] = {owner: sorted(groups) for owner, groups in sorted(found.items())}
            if identity_discovery_types is not None:
                output['discovered_types'] = sorted(discovered_types)
            # Opt-in planner additionally needs the existing exact class
            # name/base inventory from the *same* decoded reference bytes.
            if not identity_hierarchy_names:
                return output
        if identity_nominal_properties:
            # Complete, public top-level nongeneric nominal TypeDef identities
            # from these exact bytes. Never treat a TypeRef or forwarder as a
            # declaration. The outer catalog must resolve each signature
            # descriptor to exactly one matching defining reference.
            type_rows, blocked_types = {}, set()
            for o in range(1, len(definitions)):
                nested_identity = nested_typedef_name(o) if o in nested_children else None
                name = nested_identity[0] if nested_identity else definitions[o]
                if (o in nested_children and nested_identity is None or not name or
                        not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\+[A-Za-z_]\w*)*', name, re.ASCII)):
                    continue
                flags, base, _, _ = details[o]
                if (name in type_rows or name in blocked_types or
                        (not nested_identity and flags & 7 != 1) or
                        (nested_identity and (not nested_identity[2] or flags & 0x20 or
                         type_name(base) in ('System.ValueType','System.Enum'))) or o in generic_types):
                    blocked_types.add(name)
                    type_rows.pop(name, None)
                    continue
                base_name = type_name(base)
                kind = ('interface' if flags & 0x20 else 'class' if name in ('System.ValueType', 'System.Enum')
                        else 'enum' if base_name == 'System.Enum' else 'struct' if base_name == 'System.ValueType' else 'class')
                type_rows[name] = {'token': 0x02000000 | o, 'kind': kind,
                                   'base': exact_type_identity(base) if kind in ('enum', 'struct') else None}
                if kind=='enum' and name in identity_constructor_enums:
                    members=exact_enum_members(o)
                    if members:
                        type_rows[name]['enum_members']=members
                if nested_identity:
                    type_rows[name]['enclosing_tokens'] = [0x02000000 | p for p in nested_identity[1]]
            output['nominal_types'] = type_rows
            output['nominal_blocked'] = sorted(blocked_types)
            output['nominal_forwarded'] = sorted(forwarded)
        if identity_forwarders:
            # A top-level ECMA ExportedType Forwarder points to precisely
            # one AssemblyRef, not to a filename, nested ExportedType,
            # File table, retargetable name or arbitrarily guessed owner.
            forwards = {}
            for j in range(rows[39]):
                at = offsets[39] + j * sizes[39]
                owner = qualified(at, 8)
                if owner not in identity_requests and not identity_nominal_properties and not identity_qualifier_forwarders:
                    continue
                flags = number('I', at)
                type_def_id = number('I', at + 4)
                impl = integer(at + 8 + 2 * string_size, coded(2, (38, 35, 39)))
                row, tag = impl >> 2, impl & 3
                target = None
                if (flags in (0x00200000, 0x00200001) and not type_def_id and
                        tag == 1 and 1 <= row <= rows[35]):
                    # A nonempty AssemblyRef.HashValue needs its own exact
                    # hash algorithm proof; do not silently ignore it.
                    ref_at = offsets[35] + (row - 1) * sizes[35]
                    hash_index = integer(ref_at + 12 + blob_size + 2 * string_size, blob_size)
                    if not hash_index:
                        target = assembly_reference(row)
                forwards[owner] = None if owner in forwards else target
            output['forwarded_targets'] = forwards
        if identity_hierarchy_names:
            # Optional complete direct-name inventory and assembly-scoped
            # class base edges. Existing declaration groups do not
            # distinguish absent from unsupported, so they cannot prove
            # inherited lookup without this independent metadata.
            names = frozenset(identity_hierarchy_names)
            hierarchy, blocked = {}, set()
            for o in range(1, len(definitions)):
                nested_identity = nested_typedef_name(o) if identity_nominal_properties and o in nested_children else None
                if o in nested_children and not nested_identity:
                    continue
                owner = nested_identity[0] if nested_identity else definitions[o]
                if not owner or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\+[A-Za-z_]\w*)*', owner):
                    continue
                flags, base, field_start, method_start = details[o]
                if (owner in hierarchy or owner in blocked or
                        (not nested_identity and flags & 0x27 != 1) or
                        (nested_identity and owner not in output.get('nominal_types', {})) or o in generic_types or
                        type_name(base) in ('System.ValueType', 'System.Enum') or
                        owner == 'System.Object' and base):
                    blocked.add(owner)
                    hierarchy.pop(owner, None)
                    continue
                end_fields, end_methods = details[o+1][2:] if o+1 < len(details) else (rows[4]+1, rows[6]+1)
                direct = {string(integer(offsets[4] + (r-1)*sizes[4] + 2, string_size))
                          for r in range(field_start,end_fields)}
                direct.update(string(integer(offsets[20] + (r-1)*sizes[20] + 2, string_size))
                              for r in range(*maps[20].get(o,(0,0))))
                direct.update(string(integer(offsets[23] + (r-1)*sizes[23] + 2, string_size))
                              for r in range(*maps[23].get(o,(0,0))))
                direct.update(name.split(chr(96),1)[0] for name in nested.get(o,()))
                # Include non-public and malformed members as hiding
                # blockers, even if C# might otherwise skip them.
                for r in range(method_start,end_methods):
                    name = string(integer(offsets[6] + (r-1)*sizes[6] + 8, string_size))
                    direct.add(name)
                    if name.startswith(('get_','set_')):
                        direct.add(name[4:])
                hierarchy[owner] = {'base': exact_type_identity(base), 'declared': sorted(direct & names)}
            output['hierarchy'] = hierarchy
            output['hierarchy_blocked'] = sorted(blocked)
            output['hierarchy_forwarded'] = sorted(forwarded)
        def exact_generic_property_owner(o, owner):
            # Scope: ordinary public top-level closed generic definition
            # with complete invariant, unconstrained formal slots. No
            # method/return VAR substitution or generic inheritance proof.
            if not (identity_generic_properties or identity_generic_methods or identity_generic_indexers) or o in nested_children:
                return None
            match = re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*' + chr(96) + r'([1-9][0-9]*)', owner, re.ASCII)
            if not match or details[o][0] & 7 != 1:
                return None
            arity = int(match[1])
            if not 1 <= arity <= 8:
                return None
            slots = generic_type_slots.get(o, ())
            if (len(slots) != arity or sorted(number for number, _, _ in slots) != list(range(arity)) or
                    any(flags or parameter in constrained_generic_parameters for _, flags, parameter in slots)):
                return None
            return arity

        def exact_generic_owner_method(row, arity):
            # Ordinary non-generic instance method, exact intrinsic or owner
            # VAR parameter slots. No MVAR, nominal conversions, arrays,
            # ref, custom modifiers, optional or open result substitution.
            at = offsets[6] + (row - 1) * sizes[6]
            flags = number('H', at + 6)
            if (flags & 7 != 6 or flags & (0x10 | 0x800 | 0x1000 | 0x2000) or
                    row in generic_methods or associated_methods.get(row, 0)):
                return None
            blob_index = integer(at + 8 + string_size, blob_size)
            if not blobs or not 0 < blob_index < blobs_size:
                return None
            length, start = compressed(blobs + blob_index, blobs + blobs_size)
            end = start + length
            if end > blobs + blobs_size or start >= end or number('B', start) != 0x20:
                return None
            count, start = compressed(start + 1, end)
            if not 0 <= count <= 32 or start >= end:
                return None
            result = primitive.get(number('B', start))
            if result is None:
                return None
            start += 1
            arguments, slots = [], []
            for _ in range(count):
                if start >= end:
                    return None
                element = number('B', start)
                start += 1
                if element == 0x13:
                    slot, start = compressed(start, end)
                    if not 0 <= slot < arity:
                        return None
                    arguments.append('!' + str(slot))
                    slots.append(slot)
                else:
                    value = primitive.get(element)
                    if value is None or value == 'System.Void':
                        return None
                    arguments.append(value)
                    slots.append(None)
            if start != end or not required_parameters(row, count):
                return None
            return result, tuple(arguments), tuple(slots)

        for owner, requested in identity_requests.items():
            nested_owner = '+' in owner
            if nested_owner and identity_nominal_properties:
                owners = [j for j in nested_children if (proof := nested_typedef_name(j)) and proof[0] == owner]
            elif nested_owner:
                owners = []
            else:
                owners = [j for j in range(1, len(definitions)) if definitions[j] == owner]
            if not owners:
                continue
            groups = output['defined'][owner] = {}
            arity = exact_generic_property_owner(owners[0], owner) if len(owners) == 1 else None
            if (len(owners) != 1 or
                    (nested_owner and owner not in output.get('nominal_types', {})) or
                    (not nested_owner and details[owners[0]][0] & 7 != 1) or
                    owners[0] in generic_types and arity is None or
                    chr(96) in owner and arity is None):
                groups.update({name: None for name in requested})
                continue
            o = owners[0]
            _, _, field_start, method_start = details[o]
            end_fields, end_methods = details[o + 1][2:] if o + 1 < len(details) else (rows[4] + 1, rows[6] + 1)
            fields = {string(integer(offsets[4] + (r - 1) * sizes[4] + 2, string_size))
                      for r in range(field_start, end_fields)}
            events = {string(integer(offsets[20] + (r - 1) * sizes[20] + 2, string_size))
                      for r in range(*maps[20].get(o, (0, 0)))}
            for name in requested:
                groups[name] = None
                if name in fields or name in events or name in nested.get(o, ()):
                    continue
                method_rows, all_named_methods, accessor_names = [], [], []
                complete_group = not any(n.split(chr(96))[0] == name for n in nested.get(o, ()))
                for row in range(method_start, end_methods):
                    at = offsets[6] + (row - 1) * sizes[6]
                    method_name = string(integer(at + 8, string_size))
                    if method_name == name:
                        all_named_methods.append(row)
                        if number('H', at + 6) & 7 == 6:
                            method_rows.append(row)
                        else:
                            complete_group = False
                    if (identity_hierarchy_names or identity_nominal_properties or identity_indexers or arity) and method_name in ('get_' + name, 'set_' + name):
                        accessor_names.append(row)
                props = [r for r in range(*maps[23].get(o, (0, 0)))
                         if string(integer(offsets[23] + (r - 1) * sizes[23] + 2, string_size)) == name]
                if identity_linq_extensions and owner=='System.Linq.Enumerable' and name in ('Where','Select'):
                    if complete_group and not props:
                        groups[name]=exact_linq_group(o,method_rows,all_named_methods,name)
                    continue
                if nested_owner and identity_nested_methods and method_rows and not props:
                    # Single complete ordinary instance MethodDef, void
                    # return and one exact top-level nominal class formal.
                    # Never select from an overload/unknown/private group.
                    if (not complete_group or len(method_rows) != 1 or len(all_named_methods) != 1 or
                            accessor_names or name.startswith('.')):
                        continue
                    row = method_rows[0]
                    at = offsets[6] + (row - 1) * sizes[6]
                    flags = number('H', at + 6)
                    if (flags & (0x10 | 0x800 | 0x1000) or row in generic_methods or associated_methods.get(row,0) or
                            not required_parameters(row,1)):
                        continue
                    sig = signature(integer(at + 8 + string_size, blob_size), {0x20}, allow_nominal=True)
                    if (not sig or sig[1] != 'System.Void' or len(sig[2]) != 1 or
                            not isinstance(sig[2][0],dict) or sig[2][0].get('value_type') is not False or
                            '+' in sig[2][0]['owner']):
                        continue
                    formal = sig[2][0]
                    groups[name] = [{'kind':'method','name':name,'static':False,'return_type':'System.Void',
                                     'parameter_types':[formal['owner']],'required_parameters':True,
                                     'metadata_token':0x06000000 | row,'nested_method':True,
                                     'nominal_parameter':formal}]
                    continue
                if nested_owner and (not props or all_named_methods):
                    continue
                if arity and identity_generic_methods and name in ('Add', 'Remove', 'Contains'):
                    if not method_rows or props or not complete_group or len(method_rows) != len(all_named_methods):
                        continue
                    members, signatures = [], set()
                    for row in method_rows:
                        info = exact_generic_owner_method(row, arity)
                        if not info:
                            break
                        result, args, slots = info
                        if args in signatures:
                            break
                        signatures.add(args)
                        members.append({'kind':'method','name':name,'static':False,
                                        'return_type':result,'parameter_types':list(args),
                                        'required_parameters':True,'generic_owner_arity':arity,
                                        'declaring_type_token':0x02000000 | o,'owner_parameter_slots':list(slots),
                                        'metadata_token':0x06000000 | row})
                    if len(members) == len(method_rows):
                        groups[name] = members
                    continue
                if arity and identity_generic_indexers and identity_indexers and name == 'Item':
                    if props and not all_named_methods:
                        groups[name] = exact_indexer_group(o, owner, name, props, method_start, end_methods,
                                                           accessor_names, generic_arity=arity)
                    continue
                if arity and name == '.ctor' and identity_generic_methods and identity_constructor_arity and owner == 'System.Collections.Generic.List`1':
                    # Publish only the exact zero-argument target after every
                    # other constructor is proved fixed and nonzero arity.
                    if props or accessor_names or not complete_group or not method_rows or details[o][0] & (0x20 | 0x80):
                        continue
                    arities = {row: fixed_constructor_arity(row, list_generic=True) for row in all_named_methods}
                    zeros = [row for row, count in arities.items() if count == 0]
                    if len(zeros) != 1 or any(count is None for count in arities.values()) or len(arities) < 2:
                        continue
                    row = zeros[0]
                    info = constructor_signature(row)
                    if not info or info[0] or info[1] or row not in method_rows:
                        continue
                    groups[name] = [{'kind':'method','name':name,'static':False,'return_type':'System.Void',
                                     'parameter_types':[],'required_parameters':True,'constructor':True,
                                     'nominal_parameters':[],'generic_owner_arity':arity,
                                     'declaring_type_token':0x02000000 | o,'owner_parameter_slots':[],
                                     'metadata_token':0x06000000 | row,
                                     'constructor_arity_blockers':[{'MetadataToken':0x06000000|r,'Arity':count}
                                                                   for r,count in arities.items() if r != row]}]
                    continue
                if arity and (not identity_generic_properties or name not in ('Count', 'Capacity') or len(props) != 1 or all_named_methods):
                    continue
                if not arity and identity_indexers and props and not all_named_methods:
                    # Attempt only genuinely indexed default-member rows.
                    # Ordinary non-indexed properties retain the old path.
                    indexed = []
                    for prop in props:
                        at = offsets[23] + (prop - 1) * sizes[23]
                        sig = signature(integer(at + 2 + string_size, blob_size), {0x28}, allow_nominal=True)
                        indexed.append(bool(sig and sig[2]))
                    if any(indexed):
                        if all(indexed):
                            groups[name] = exact_indexer_group(o, owner, name, props, method_start, end_methods, accessor_names)
                        continue
                if name == '.ctor':
                    if not method_rows or props or details[o][0] & (0x20 | 0x80):
                        continue
                    members, signatures = [], set()
                    enum_group=(identity_constructor_enums and all(fixed_constructor_arity(row) is not None
                                                                  for row in all_named_methods))
                    if complete_group:
                        for row in method_rows:
                            info = constructor_signature(row)
                            if not info:
                                break
                            args, nominal, enum_formals = info
                            if args in signatures or not required_parameters(row, len(args)):
                                break
                            signatures.add(args)
                            members.append({'kind': 'method', 'name': name, 'static': False,
                                            'return_type': 'System.Void', 'parameter_types': list(args),
                                            'required_parameters': True, 'constructor': True,
                                            'nominal_parameters': list(nominal),
                                            'metadata_token': 0x06000000 | row})
                            if enum_group and enum_formals:
                                members[-1]['constructor_enum_formals']=enum_formals
                        if len(members) == len(method_rows):
                            groups[name] = members
                            continue
                    if (not identity_constructor_arity or
                            any(n.split(chr(96))[0] == name for n in nested.get(o, ()))):
                        continue
                    # All constructors, including inaccessible or opaque
                    # signatures, must have a proved fixed required arity.
                    # Only arities with no omitted candidates are publishable.
                    arities = {row: fixed_constructor_arity(row) for row in all_named_methods}
                    if not arities or any(count is None for count in arities.values()):
                        continue
                    candidates, signatures, blocked = {}, set(), set()
                    for row,count in arities.items():
                        info = constructor_signature(row)
                        if not info:
                            blocked.add(count)
                            continue
                        args,nominal,enum_formals = info
                        if args in signatures:
                            blocked.add(count)
                        signatures.add(args)
                        candidates[row] = {'kind':'method','name':name,'static':False,
                                           'return_type':'System.Void','parameter_types':list(args),
                                           'required_parameters':True,'constructor':True,
                                           'nominal_parameters':list(nominal),'metadata_token':0x06000000|row}
                        if enum_group and enum_formals:
                            candidates[row]['constructor_enum_formals']=enum_formals
                    blockers = [{'MetadataToken':0x06000000|row,'Arity':count}
                                for row,count in arities.items() if count in blocked]
                    members = [dict(value, constructor_arity_blockers=blockers)
                               for row,value in candidates.items() if arities[row] not in blocked]
                    if members and blockers:
                        groups[name]=members
                    continue
                if (method_rows or (identity_hierarchy_names or identity_nominal_properties) and all_named_methods) and props:
                    continue
                if owner=='System.Resources.ResourceManager' and name=='GetObject' and identity_nominal_properties:
                    # The complete ordinary public group in desktop/modern
                    # CLR refs: GetObject(string) and GetObject(string,CultureInfo).
                    # Preserve the actual nominal formal, never approximate an
                    # applicability competitor by arity or a guessed conversion.
                    if (not complete_group or props or accessor_names or len(method_rows)!=2 or
                            len(all_named_methods)!=2):
                        continue
                    members,signatures=[],set()
                    for row in method_rows:
                        at=offsets[6]+(row-1)*sizes[6]
                        flags=number('H',at+6)
                        if (flags & (0x10|0x800|0x1000) or row in generic_methods or associated_methods.get(row)):
                            break
                        sig=signature(integer(at+8+string_size,blob_size),{0x20},allow_nominal=True)
                        if not sig or sig[1]!='System.Object' or not required_parameters(row,len(sig[2])):
                            break
                        args=sig[2]
                        formal=None
                        if args==('System.String',):
                            names=['System.String']
                        elif (len(args)==2 and args[0]=='System.String' and isinstance(args[1],dict) and
                                args[1].get('owner')=='System.Globalization.CultureInfo' and args[1].get('value_type') is False):
                            names=['System.String','System.Globalization.CultureInfo']
                            formal=args[1]
                        else:
                            break
                        if tuple(names) in signatures:
                            break
                        signatures.add(tuple(names))
                        member={'kind':'method','name':name,'static':False,'return_type':'System.Object',
                                'parameter_types':names,'required_parameters':True,'resource_object_group':True,
                                'metadata_token':0x06000000|row}
                        if formal is not None:
                            member['culture_formal']=formal
                        members.append(member)
                    if len(members)==2 and signatures=={('System.String',),('System.String','System.Globalization.CultureInfo')}:
                        groups[name]=members
                    continue
                if owner == 'System.String' and name == 'Trim' and method_rows:
                    # The exact CLR vector overload is retained as an opaque
                    # applicability competitor. A fixed identity scalar overload
                    # always beats expanded params; we never emit the vector.
                    # Unknown/inaccessible/duplicate shapes poison the group.
                    if not complete_group or props or accessor_names or len(method_rows) != len(all_named_methods):
                        continue
                    members, signatures = [], set()
                    for row in method_rows:
                        at = offsets[6] + (row - 1) * sizes[6]
                        flags = number('H', at + 6)
                        if flags & (0x10 | 0x800 | 0x1000) or row in generic_methods or associated_methods.get(row):
                            break
                        scalar = method_row(row, self_owner_row=o)
                        if scalar and scalar[3] == 'System.String' and scalar[4] in ((), ('System.Char',)):
                            args = scalar[4]
                            if not required_parameters(row,len(args)):
                                break
                        else:
                            # Decode exactly instance string Trim(char[]) by
                            # its complete signature blob, not parameter names.
                            value = integer(at + 8 + string_size, blob_size)
                            if not blobs or not 0 < value < blobs_size:
                                break
                            length, start = compressed(blobs + value, blobs + blobs_size)
                            if length != 5 or start + length > blobs + blobs_size or bytes(data[start:start+length]) != bytes((0x20,1,0x0e,0x1d,0x03)):
                                break
                            args = ('System.Char[]',)
                        if args in signatures:
                            break
                        signatures.add(args)
                        members.append({'kind':'method','name':name,'static':False,
                                        'return_type':'System.String','parameter_types':list(args),
                                        'required_parameters':args != ('System.Char[]',),
                                        'trim_group':len(method_rows),'metadata_token':0x06000000 | row})
                    if len(members)==len(method_rows) and signatures in (
                            {(),('System.Char[]',)}, {(),('System.Char',),('System.Char[]',)}):
                        groups[name]=members
                    continue
                if method_rows:
                    members, signatures = [], set()
                    for row in method_rows:
                        info = method_row(row, self_owner_row=o)
                        if not info or name.startswith('.'):
                            break
                        _, _, static, result, args = info
                        key = static, args
                        if key in signatures:
                            break
                        signatures.add(key)
                        member = {'kind': 'method', 'name': name, 'static': static,
                                  'return_type': result, 'parameter_types': list(args),
                                  'required_parameters': complete_group and required_parameters(row, len(args)),
                                  'metadata_token': 0x06000000 | row}
                        if owner not in primitive.values() and owner in (result, *args):
                            member.update(self_type_token=0x02000000 | o, self_type_kind=self_owner_kind(o))
                        members.append(member)
                    if len(members) == len(method_rows):
                        groups[name] = members
                elif len(props) == 1:
                    prop = props[0]
                    at = offsets[23] + (prop - 1) * sizes[23]
                    sig = signature(integer(at + 2 + string_size, blob_size), {0x08, 0x28},
                                    allow_nominal=identity_nominal_properties and not arity)
                    accessors = semantics.get(prop, {})
                    if (not sig or sig[1] == 'System.Void' or sig[2] or
                            set(accessors) not in ({2}, {1, 2}) or any(len(v) != 1 for v in accessors.values()) or
                            any(not method_start <= v[0] < end_methods for v in accessors.values())):
                        continue
                    static, result = sig[0] == 0x08, sig[1]
                    if nested_owner and static:
                        continue
                    getter = accessors[2][0]
                    gi = method_row(getter, accessor=True)
                    if (not gi or gi[0] != 'get_' + name or gi[1] & 7 != 6 or gi[2:] != (static, result, ())):
                        continue
                    setter = accessors.get(1, [None])[0]
                    if (identity_hierarchy_names or identity_nominal_properties or arity) and set(accessor_names) != {r for r in (getter, setter) if r is not None}:
                        continue
                    setter_public = None
                    if setter is not None:
                        si = method_row(setter, accessor=True)
                        if not si or si[0] != 'set_' + name or si[2:] != (static, 'System.Void', (result,)):
                            continue
                        setter_public = si[1] & 7 == 6
                    row = {'kind': 'property', 'name': name, 'static': static,
                           'return_type': result['owner'] if isinstance(result, dict) else result, 'parameter_types': [],
                           'metadata_token': 0x17000000 | prop,
                           'getter_token': 0x06000000 | getter,
                           'setter_token': (0x06000000 | setter) if setter is not None else None,
                           'setter_public': setter_public}
                    if arity:
                        if static or result not in primitive.values() or result == 'System.Void':
                            continue
                        row.update(generic_owner_arity=arity, declaring_type_token=0x02000000 | o)
                    if isinstance(result, dict):
                        row['nominal_return'] = result
                    groups[name] = [row]
        return output

    # Method-level ExtensionAttribute is a complete collision inventory for
    # C# extension lookup, including internal types and duplicate type names.
    # Scan independently from the public type catalog.
    exact_extension_rows = []
    # The complete TypeDef attribute inventory can disprove the special
    # interpolation-handler conversion for an exact non-generic struct.
    # An unresolved CA constructor is a blocker, not evidence of absence.
    handler_metadata_complete = False
    handler_blockers = set()
    non_handler_structs = set()
    if extension_methods is not None:
        legacy_attribute = 'System.Runtime.CompilerServices.ExtensionAttribute'
        block_attribute = 'System.Runtime.CompilerServices.ExtensionMarkerAttribute'
        if block_attribute in refs:
            extension_methods.add(None)  # Unsupported C# 14 extension metadata.
        local_markers = [i for i, name in enumerate(definitions) if name == block_attribute]
        member_ref_width = coded(3, (2, 1, 26, 6, 27))
        ca_parents = (6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17, 26, 27, 32, 35, 38, 39, 40, 42, 44, 43)
        ca_parent_width = coded(5, ca_parents)
        ca_type_width = coded(3, (6, 10))
        method_starts = [item[3] for item in details[1:]]
        method_lists_valid = (not rows[5] and
                              (not rows[6] or method_starts and method_starts[0] == 1) and
                              all(1 <= start <= rows[6] + 1 for start in method_starts) and
                              method_starts == sorted(method_starts))
        handler_metadata_complete = method_lists_valid and 'op_Implicit' in member_names
        if handler_metadata_complete:
            # Generic metadata names normally carry a backtick, but the
            # actual GenericParam owner rows are the stronger absence proof.
            owner_width = coded(1, (2, 6))
            for i in range(rows[42]):
                at = offsets[42] + i * sizes[42]
                generic_owner = integer(at + 4, owner_width)
                row, tag = generic_owner >> 1, generic_owner & 1
                if not 1 <= row <= rows[6 if tag else 2]:
                    handler_metadata_complete = False
                    break
                if not tag:
                    handler_blockers.add(row)
        scoped_inventory = isinstance(extension_methods, ExtensionInventory)
        nested_owners, nested_parent, nested_children = set(), {}, {}
        nested_valid = True
        if scoped_inventory or local_markers:
            for i in range(rows[41]):
                at = offsets[41] + i * sizes[41]
                child, outer = integer(at, index(2)), integer(at + index(2), index(2))
                if (not 1 <= child < len(definitions) or not 1 <= outer < len(definitions) or
                        child == outer or child in nested_parent):
                    nested_valid = False
                nested_owners.add(child)
                nested_parent[child] = outer
                nested_children.setdefault(outer, []).append(child)
        if scoped_inventory and (not method_lists_valid or not nested_valid):
            extension_methods.scope_complete = False

        def method_owner_index(row):
            if not method_lists_valid or not 1 <= row <= rows[6]:
                return None
            owner_index = bisect_right(method_starts, row)
            return owner_index if 1 <= owner_index < len(definitions) else None

        def method_ctor(row):
            owner_index = method_owner_index(row)
            if owner_index is None:
                return None
            at = offsets[6] + (row - 1) * sizes[6]
            constructor = string(integer(at + 8, string_size))
            owner = definitions[owner_index]
            return (owner, constructor) if owner and constructor else None

        def attribute_constructor(encoded):
            """Resolve a CA ctor's exact nominal owner; other shapes remain unknown."""
            tag, row = encoded & 7, encoded >> 3
            if tag == 2:
                return method_ctor(row)
            if tag != 3 or not 1 <= row <= rows[10]:
                return None
            at = offsets[10] + (row - 1) * sizes[10]
            parent = integer(at, member_ref_width)
            owner_tag, owner_row = parent & 7, parent >> 3
            if owner_tag not in (0, 1):
                return None  # TypeSpec/MethodDef/ModuleRef MemberRef parents are not proved.
            owner = type_name((owner_row << 2) | owner_tag)
            constructor = string(integer(at + member_ref_width, string_size))
            return (owner, constructor) if owner and constructor else None

        def method_rows(owner_index):
            start = method_starts[owner_index - 1]
            end = method_starts[owner_index] if owner_index < len(method_starts) else rows[6] + 1
            return range(start, end)

        def method_blob(row):
            if not blobs or not 1 <= row <= rows[6]:
                return None
            at = offsets[6] + (row - 1) * sizes[6]
            value = integer(at + 8 + string_size, blob_size)
            if not 0 < value < blobs_size:
                return None
            length, cursor = compressed(blobs + value, blobs + blobs_size)
            end = cursor + length
            return (cursor, end) if cursor < end <= blobs + blobs_size else None

        def ordinary_static_signature(row):
            """Restricted complete default static signature (no VAR/TypeSpec guessing)."""
            bounds = method_blob(row)
            if not bounds:
                return None
            start, end = bounds
            if number('B', start) != 0x00:
                return None
            count, cursor = compressed(start + 1, end)
            if count > 64:
                return None
            # A nominal class/value type or primitive result/parameter;
            # match the exact raw CLI signature only after full decoding.
            for position in range(count + 1):
                if cursor >= end:
                    return None
                kind = number('B', cursor)
                cursor += 1
                if kind in (0x11, 0x12):
                    encoded, cursor = compressed(cursor, end)
                    nominal = type_name(encoded)
                    if not nominal or chr(96) in nominal:
                        return None
                elif (kind == 0x01 and position != 0 or kind not in (
                        0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b,
                        0x0c, 0x0d, 0x0e, 0x18, 0x19, 0x1c)):
                    return None
            return bytes(data[start:end]) if cursor == end else None

        def method_name_flags(row):
            at = offsets[6] + (row - 1) * sizes[6]
            return string(integer(at + 8, string_size)), number('H', at + 6)

        def local_static_extension_name(parent_tag, row, ctor, attr_value):
            """Exact C#14 static method marker, for collision inventory only.

            The grouping method and its ordinary top-level static implementation
            have the same verified signature. Use only the declaration name and
            namespace. No C#14 overload/receiver binding is inferred.
            """
            if (parent_tag != 0 or ctor & 7 != 2 or not check_local_marker or
                    method_owner_index(ctor >> 3) != local_markers[0] or
                    type_name(details[local_markers[0]][1]) != 'System.Attribute'):
                return None
            ctor_row = ctor >> 3
            ctor_name, flags = method_name_flags(ctor_row)
            ctor_blob = method_blob(ctor_row)
            if (ctor_name != '.ctor' or flags & 7 != 6 or flags & 0x1810 != 0x1800 or
                    not ctor_blob or bytes(data[ctor_blob[0]:ctor_blob[1]]) != b'\x20\x01\x01\x0e'):
                return None

            # The CA contains one SerString naming the exact marker child
            # and zero named arguments. Trailing or malformed bytes block.
            if not blobs or not 0 < attr_value < blobs_size:
                return None
            length, cursor = compressed(blobs + attr_value, blobs + blobs_size)
            end = cursor + length
            if end > blobs + blobs_size or length != 41:
                return None
            payload = bytes(data[cursor:end])
            if (payload[:3] != b'\x01\x00\x24' or payload[-2:] != b'\x00\x00' or
                    not re.fullmatch(rb'<M>\$[0-9A-F]{32}', payload[3:-2])):
                return None
            marker_name = payload[3:-2].decode('ascii')

            group = method_owner_index(row)
            outer = nested_parent.get(group)
            if (not group or not outer or outer in nested_owners or
                    not re.fullmatch(r'<G>\$[0-9A-F]{32}', definition_names[group]) or
                    details[group][0] & 7 != 2 or details[group][0] & 0x120 != 0x100 or
                    type_name(details[group][1]) != 'System.Object' or
                    not re.fullmatch(r'[A-Za-z_]\w*', definition_names[outer]) or
                    details[outer][0] & 7 not in (0, 1) or details[outer][0] & 0x1a0 != 0x180 or
                    type_name(details[outer][1]) != 'System.Object'):
                return None
            markers = [child for child in nested_children.get(group, ())
                       if definition_names[child] == marker_name]
            if len(markers) != 1:
                return None
            marker = markers[0]
            if (details[marker][0] & 7 != 2 or details[marker][0] & 0x1a0 != 0x180 or
                    type_name(details[marker][1]) != 'System.Object'):
                return None
            receiver_methods = list(method_rows(marker))
            if len(receiver_methods) != 1:
                return None
            receiver_row = receiver_methods[0]
            receiver_name, receiver_flags = method_name_flags(receiver_row)
            receiver_sig = ordinary_static_signature(receiver_row)
            if (receiver_name != '<Extension>$' or receiver_flags & 7 != 6 or
                    receiver_flags & 0x810 != 0x810 or not receiver_sig or
                    not receiver_sig.startswith(b'\x00\x01\x01')):
                return None

            name, target_flags = method_name_flags(row)
            signature = ordinary_static_signature(row)
            if (not re.fullmatch(r'[A-Za-z_]\w*', name) or target_flags & 7 != 6 or
                    target_flags & 0x810 != 0x10 or not signature):
                return None
            implementations = []
            for candidate in method_rows(outer):
                implementation_name, implementation_flags = method_name_flags(candidate)
                if (implementation_name == name and implementation_flags & 7 == 6 and
                        implementation_flags & 0x810 == 0x10 and ordinary_static_signature(candidate) == signature):
                    implementations.append(candidate)
            if len(implementations) != 1:
                return None
            at = offsets[2] + (outer - 1) * sizes[2]
            return name, string(integer(at + 4 + string_size, string_size))

        # Some target-framework polyfills declare ExtensionMarkerAttribute
        # unconditionally. A TypeDef alone does not denote an extension
        # member. Prove the local marker is unused by inspecting *all* CA
        # constructor owners (including type/property targets, not just
        # methods). Proven ordinary static declarations contribute their
        # exact collision names; other C#14 members and unknown/malformed
        # ownership still make the global inventory incomplete.
        check_local_marker = bool(local_markers)
        if check_local_marker and (len(local_markers) != 1 or not method_lists_valid or not nested_valid or
                local_markers[0] in nested_owners or details[local_markers[0]][0] & 7 not in (0, 1) or
                details[local_markers[0]][0] & 0x120 != 0x100 or
                type_name(details[local_markers[0]][1]) != 'System.Attribute'):
            extension_methods.add(None)
            check_local_marker = False

        for i in range(rows[12]):
            at = offsets[12] + i * sizes[12]
            parent = integer(at, ca_parent_width)
            parent_tag, row = parent & 31, parent >> 5
            constructor = None
            if handler_metadata_complete:
                if parent_tag >= len(ca_parents) or not 1 <= row <= rows[ca_parents[parent_tag]]:
                    handler_metadata_complete = False
                elif parent_tag == 3 and type_name(details[row][1]) == 'System.ValueType':
                    encoded = integer(at + ca_parent_width, ca_type_width)
                    constructor = attribute_constructor(encoded)
                    if (not constructor or constructor[1] != '.ctor' or constructor[0] ==
                            'System.Runtime.CompilerServices.InterpolatedStringHandlerAttribute'):
                        handler_blockers.add(row)
            if check_local_marker:
                if parent_tag >= len(ca_parents) or not 1 <= row <= rows[ca_parents[parent_tag]]:
                    extension_methods.add(None)
                    check_local_marker = False
                else:
                    encoded = integer(at + ca_parent_width, ca_type_width)
                    constructor = attribute_constructor(encoded)
                    if not constructor or constructor[1] != '.ctor':
                        extension_methods.add(None)
                        check_local_marker = False
                    elif constructor[0] == block_attribute:
                        attr_value = integer(at + ca_parent_width + ca_type_width, blob_size)
                        marker = local_static_extension_name(parent_tag, row, encoded, attr_value)
                        if not marker:
                            extension_methods.add(None)
                            check_local_marker = False
                        elif scoped_inventory:
                            extension_methods.record(*marker)
                            if marker[0] in extension_methods.exact_shapes:
                                # This records a competitor, not an exact legacy overload.
                                # ToList can exclude it only when this exact declared
                                # namespace is outside the lexical lookup scope.
                                extension_methods.exact_shapes[marker[0]].append(
                                    (marker[1] + '|?|?' if marker[0] == 'ToList' else marker[1] + '|?')
                                    if marker[0] in ('ToList', 'OfType') and valid_extension_namespace(marker[1]) else None)
                        else:
                            extension_methods.add(marker[0])
            if parent_tag or not 1 <= row <= rows[6]:
                continue
            if constructor is None:
                encoded = integer(at + ca_parent_width, ca_type_width)
                constructor = attribute_constructor(encoded)
                # A MethodDef CA constructor whose owning type cannot be
                # mapped could be a locally-defined legacy marker.
                if constructor is None and encoded & 7 == 2:
                    extension_methods.add(None)
            if constructor == (legacy_attribute, '.ctor'):
                method = offsets[6] + (row - 1) * sizes[6]
                name = string(integer(method + 8, string_size))
                if not scoped_inventory:
                    extension_methods.add(name)
                    continue
                owner_index = method_owner_index(row)
                namespace = None
                # Include internal and public top-level declaration types.
                # Nested types and nonstandard owner mapping are unproved.
                if (extension_methods.scope_complete and owner_index is not None and
                        owner_index not in nested_owners and details[owner_index][0] & 7 in (0, 1) and
                        definition_names[owner_index] != '<Module>'):
                    at = offsets[2] + (owner_index - 1) * sizes[2]
                    namespace = string(integer(at + 4 + string_size, string_size))
                extension_methods.record(name, namespace)
                if name in extension_methods.exact_shapes:
                    exact_extension_rows.append((name, owner_index if namespace is not None else None, row))

    def unconstrained_method_slots(method_row, arity, require_unconstrained=True):
        """Exactly arity unflagged generic method slots with no CLI constraints."""
        owner_width = coded(1, (2, 6))
        slots = {}
        for i in range(rows[42]):
            at = offsets[42] + i * sizes[42]
            if integer(at + 4, owner_width) != ((method_row << 1) | 1):
                continue
            position, flags = number('H', at), number('H', at + 2)
            if position in slots or (require_unconstrained and flags):
                return False
            slots[position] = i + 1
        if set(slots) != set(range(arity)):
            return False
        return not require_unconstrained or not any(
            integer(offsets[44] + i * sizes[44], index(42)) in slots.values() for i in range(rows[44]))

    def framework_static_signature(at, row, require_unconstrained=True, instance=False):
        """Exact ordinary public static CLI signature with unconstrained MVARs."""
        if not blobs or rows[5] or rows[7]:
            return None
        flags = number('H', at + 6)
        if flags & 7 != 6 or bool(flags & 0x10) == instance or flags & 0x800:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end:
            return None
        convention = number('B', cursor)
        cursor += 1
        if instance:
            convention ^= 0x20
        if convention not in (0, 0x10):
            return None
        arity = 0
        if convention:
            arity, cursor = compressed(cursor, end)
            if not 1 <= arity <= 16:
                return None
        if not unconstrained_method_slots(row, arity, require_unconstrained):
            return None
        count, cursor = compressed(cursor, end)
        if not 0 <= count <= 16:
            return None
        primitives = {1: '#void', 2: '#bool', 3: '#char', 4: '#sbyte', 5: '#byte',
                      6: '#short', 7: '#ushort', 8: '#int', 9: '#uint', 10: '#long',
                      11: '#ulong', 12: '#float', 13: '#double', 14: '#string', 28: '#object'}

        def framework_type_name(encoded, depth=0):
            # Nested generic receiver types retain outer generic slots in
            # CLI signatures (e.g. ImmutableArray<T>.Builder). Preserve the
            # exact declaring chain instead of accepting the simple name.
            if depth > 8:
                return None
            tag, row = encoded & 3, encoded >> 2
            nominal = type_name(encoded)
            if not nominal:
                return None
            if tag == 0:
                parents = [integer(offsets[41] + i * sizes[41] + index(2), index(2))
                           for i in range(rows[41])
                           if integer(offsets[41] + i * sizes[41], index(2)) == row]
                if not parents:
                    return nominal
                if len(parents) != 1:
                    return None
                outer = framework_type_name(parents[0] << 2, depth + 1)
                return outer + '+' + definition_names[row] if outer else None
            if tag == 1 and 1 <= row <= rows[1]:
                at = offsets[1] + (row - 1) * sizes[1]
                scope = integer(at, scope_size)
                if scope & 3 == 3:
                    outer = framework_type_name(((scope >> 2) << 2) | 1, depth + 1)
                    child = string(integer(at + scope_size, string_size))
                    return outer + '+' + child if outer and child else None
            return nominal

        def decode(depth=0):
            nonlocal cursor
            if cursor >= end or depth > 12:
                return None
            tag = number('B', cursor)
            cursor += 1
            if tag in primitives:
                return primitives[tag]
            if tag == 0x1e:
                slot, cursor = compressed(cursor, end)
                return '$' + str(slot) if slot < arity else None
            if tag in (0x11, 0x12):
                encoded, cursor = compressed(cursor, end)
                return framework_type_name(encoded)
            if tag == 0x1d:
                element = decode(depth + 1)
                return element + '[]' if element and element != '#void' else None
            if tag != 0x15 or cursor >= end or number('B', cursor) not in (0x11, 0x12):
                return None
            encoded, cursor = compressed(cursor + 1, end)
            target = framework_type_name(encoded)
            size, cursor = compressed(cursor, end)
            if not target or not 1 <= size <= 16:
                return None
            # This nested competitor is a class in the actual CLI table,
            # not an interface that an arbitrary collection could implement.
            if target == 'System.Collections.Immutable.ImmutableArray' + chr(96) + '1+Builder':
                row = encoded >> 2
                if (encoded & 3 or not 1 <= row < len(details) or details[row][0] & 0x20 or
                        type_name(details[row][1]) != 'System.Object'):
                    return None
            arities = [part.rpartition(chr(96))[2] for part in target.split('+') if chr(96) in part]
            if any(not count.isascii() or not count.isdecimal() for count in arities) or sum(map(int, arities)) != size:
                return None
            slots = [decode(depth + 1) for _ in range(size)]
            if any(not slot or slot == '#void' for slot in slots):
                return None
            return target + '<' + ','.join(slots) + '>'

        result = decode()
        formals = tuple(decode() for _ in range(count))
        if not result or any(not formal or formal == '#void' for formal in formals) or cursor != end:
            return None
        start = integer(at + 8 + string_size + blob_size, index(8))
        limit = (integer(at + sizes[6] + 8 + string_size + blob_size, index(8))
                 if row < rows[6] else rows[8] + 1)
        if not 1 <= start <= limit <= rows[8] + 1:
            return None
        flags = {}
        for param in range(start, limit):
            entry = offsets[8] + (param - 1) * sizes[8]
            sequence = number('H', entry + 2)
            if sequence > count or sequence in flags:
                return None
            flags[sequence] = number('H', entry)
        if (set(flags) - {0} != set(range(1, count + 1)) or
                any(flags[i] & (1 | 2 | 0x10) for i in range(1, count + 1))):
            return None
        return arity, result, formals

    def exact_tolist_shape(owner_index, row):
        """Known CLR generic extension's exact List<MVAR0> result and formal."""
        if not owner_index or rows[5] or rows[7] or not blobs:
            return None
        owner = definitions[owner_index]
        formal = {'System.Linq.Enumerable': 'System.Collections.Generic.IEnumerable',
                  'System.Linq.ParallelEnumerable': 'System.Linq.ParallelQuery'}.get(owner)
        owner_flags = details[owner_index][0]
        if (not formal or owner_flags & 7 != 1 or owner_flags & 0x180 != 0x180 or
                not unconstrained_method_slots(row, 1)):
            return None
        at = offsets[6] + (row - 1) * sizes[6]
        flags = number('H', at + 6)
        if flags & 7 != 6 or not flags & 0x10 or flags & 0x800:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x10:
            return None
        arity, cursor = compressed(cursor + 1, end)
        count, cursor = compressed(cursor, end)
        if arity != 1 or count != 1:
            return None
        for stem in ('System.Collections.Generic.List', formal):
            if cursor + 2 > end or number('B', cursor) != 0x15 or number('B', cursor + 1) != 0x12:
                return None
            encoded, cursor = compressed(cursor + 2, end)
            slots, cursor = compressed(cursor, end)
            if (type_name(encoded) != stem + chr(96) + '1' or slots != 1 or
                    cursor >= end or number('B', cursor) != 0x1e):
                return None
            slot, cursor = compressed(cursor + 1, end)
            if slot != 0:
                return None
        if cursor != end:
            return None
        start = integer(at + 8 + string_size + blob_size, index(8))
        limit = (integer(at + sizes[6] + 8 + string_size + blob_size, index(8))
                 if row < rows[6] else rows[8] + 1)
        if not 1 <= start <= limit <= rows[8] + 1:
            return None
        flags = {}
        for param in range(start, limit):
            entry = offsets[8] + (param - 1) * sizes[8]
            sequence = number('H', entry + 2)
            if sequence not in (0, 1) or sequence in flags:
                return None
            flags[sequence] = number('H', entry)
        return owner if 1 in flags and not flags[1] & (1 | 2 | 0x10) else None

    def attribute_method_constraint(row):
        """Exact method slot zero constrained only to System.Attribute."""
        width = coded(1, (2, 6))
        slots = [i + 1 for i in range(rows[42])
                 if integer(offsets[42] + i * sizes[42] + 4, width) == ((row << 1) | 1)]
        if len(slots) != 1:
            return False
        slot = slots[0]
        at = offsets[42] + (slot - 1) * sizes[42]
        if number('H', at) != 0 or number('H', at + 2) != 0:
            return False
        constraints = [type_name(integer(offsets[44] + i * sizes[44] + index(42), type_size))
                       for i in range(rows[44]) if integer(offsets[44] + i * sizes[44], index(42)) == slot]
        return constraints == ['System.Attribute']

    datarow_signatures, grouped_signatures, anonymous_pipeline_signatures = {}, {}, {}
    attribute_extension_signatures = {}
    for name, owner_index, row in exact_extension_rows:
        if name in ('AsEnumerable', 'Field', 'Select', 'Where', 'Any', 'ToArray'):
            shape = None
            if owner_index:
                definition = definitions[owner_index]
                namespace = string(integer(offsets[2] + (owner_index - 1) * sizes[2] + 4 + string_size, string_size))
                if valid_extension_namespace(namespace) and '|' not in definition:
                    # Preserve exact namespace and owner for every competitor,
                    # even when its signature is unsupported. Scoped selection
                    # may only ignore an owner outside the visible namespaces.
                    shape = namespace + '|' + definition
                    at = offsets[6] + (row - 1) * sizes[6]
                    datarow_signatures.setdefault(definition, {}).setdefault(name, []).append(
                        framework_static_signature(at, row, require_unconstrained=(
                            definition != "System.Data.TypedTableBaseExtensions")))
        elif name in ('GroupBy', 'First', 'FirstOrDefault', 'ToDictionary'):
            shape = None
            if owner_index:
                at = offsets[2] + (owner_index - 1) * sizes[2]
                namespace = string(integer(at + 4 + string_size, string_size))
                declaring = definitions[owner_index]
                if valid_extension_namespace(namespace) and '|' not in declaring:
                    shape = namespace + '|' + declaring
                    if name in member_names:
                        method = offsets[6] + (row - 1) * sizes[6]
                        proof = framework_static_signature(method, row)
                        grouped_signatures.setdefault(declaring, {}).setdefault(name, []).append(proof)
        elif name in ('Count', 'OrderBy'):
            shape = None
            if owner_index:
                at = offsets[2] + (owner_index - 1) * sizes[2]
                namespace = string(integer(at + 4 + string_size, string_size))
                declaring = definitions[owner_index]
                if valid_extension_namespace(namespace) and '|' not in declaring:
                    shape = namespace + '|' + declaring
                    if name in member_names:
                        method = offsets[6] + (row - 1) * sizes[6]
                        proof = framework_static_signature(method, row, require_unconstrained=(
                            declaring != 'System.MemoryExtensions' and declaring != 'System.Data.TypedTableBaseExtensions'))
                        anonymous_pipeline_signatures.setdefault(declaring, {}).setdefault(name, []).append(proof)
        elif name == 'GetCustomAttribute':
            shape = None
            if owner_index:
                at = offsets[2] + (owner_index - 1) * sizes[2]
                namespace = string(integer(at + 4 + string_size, string_size))
                declaring = definitions[owner_index]
                if valid_extension_namespace(namespace) and '|' not in declaring:
                    shape = namespace + '|' + declaring
                    if name in member_names:
                        method = offsets[6] + (row - 1) * sizes[6]
                        proof = framework_static_signature(method, row, require_unconstrained=False)
                        if proof and proof[0]:
                            proof = ((proof[0], '$0:Attribute', proof[2]) if proof[:2] == (1, '$0') and
                                     attribute_method_constraint(row) else None)
                        attribute_extension_signatures.setdefault(declaring, {}).setdefault(name, []).append(proof)
        elif name == 'ToList':
            shape = None
            if owner_index:
                at = offsets[2] + (owner_index - 1) * sizes[2]
                namespace = string(integer(at + 4 + string_size, string_size))
                declaring = definitions[owner_index]
                if valid_extension_namespace(namespace) and '|' not in declaring:
                    proved = exact_tolist_shape(owner_index, row)
                    shape = namespace + '|' + declaring + ('|standard' if proved == declaring else '|?')
        elif name == 'OfType':
            shape = None
            if owner_index:
                at = offsets[2] + (owner_index - 1) * sizes[2]
                namespace = string(integer(at + 4 + string_size, string_size))
                declaring = definitions[owner_index]
                if valid_extension_namespace(namespace) and '|' not in declaring:
                    shape = namespace + '|' + declaring
        else:
            shape = definitions[owner_index] if owner_index else None
        extension_methods.exact_shapes[name].append(shape)

    def generic_ancestry(encoded):
        """Decode generic TypeSpec ancestry with positional VAR or nested generic VARs."""
        tag, row = encoded & 3, encoded >> 2
        if tag != 2 or not 1 <= row <= rows[27] or not blobs:
            return None
        value = integer(offsets[27] + (row - 1) * sizes[27], blob_size)
        if not value or value >= blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size:
            return None

        def read_generic(depth):
            nonlocal cursor
            if (depth > 8 or cursor + 2 > end or number('B', cursor) != 0x15 or
                    number('B', cursor + 1) not in ((0x12,) if depth == 0 else (0x11, 0x12))):
                return None
            definition, cursor = compressed(cursor + 2, end)
            name = type_name(definition)
            count, cursor = compressed(cursor, end)
            if not name or not 0 < count <= 16 or not name.endswith(chr(96) + str(count)):
                return None
            arguments = []
            for _ in range(count):
                if cursor >= end:
                    return None
                kind = number('B', cursor)
                if kind == 0x13:  # VAR, not MVAR
                    position, cursor = compressed(cursor + 1, end)
                    if position >= 16:
                        return None
                    arguments.append(position)
                elif kind == 0x15:
                    argument = read_generic(depth + 1)
                    if argument is None:
                        return None
                    arguments.append(argument)
                else:
                    return None
            return name, tuple(arguments)

        result = read_generic(0)
        return result if cursor == end else None

    def getter_return(at, indexed):
        if not blobs:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not value or value >= blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end:
            raise ValueError('Invalid CLI method signature.')
        convention = number('B', cursor)
        cursor += 1
        if convention & 0x10:
            _, cursor = compressed(cursor, end)
        count, cursor = compressed(cursor, end)
        if bool(count) != indexed:
            return None
        while cursor < end and number('B', cursor) in (0x1f, 0x20):
            _, cursor = compressed(cursor + 1, end)
        if cursor >= end:
            return None
        kind = number('B', cursor)
        if not indexed and convention == 0x20 and kind == 0x15 and cursor + 1 < end and number('B', cursor + 1) == 0x12:
            encoded, position = compressed(cursor + 2, end)
            definition = type_name(encoded)
            count, position = compressed(position, end)
            allowed = {'System.Collections.Generic.' + base + chr(96) + '1' for base in
                       ('IEnumerable', 'IList', 'ICollection', 'IReadOnlyList', 'IReadOnlyCollection')}
            if definition in allowed and count == 1 and position < end:
                slot_kind = number('B', position)
                if slot_kind == 0x12:
                    slot, position = compressed(position + 1, end)
                    element = type_name(slot)
                    if element and position == end:
                        return '@external::' + definition + '<external::' + element + '>'
        if kind in (0x0e, 0x1c):
            return 'string' if kind == 0x0e else 'object'
        if kind == 0x12:
            encoded, _ = compressed(cursor + 1, end)
            name = type_name(encoded)
            return {'System.String': 'string', 'System.Object': 'object'}.get(
                name, '@external::' + name if name else None)
        return None

    def generic_accessor_signature(at, arity, parameters, setter=False, integer_index=False):
        """Exact instance getter VAR or void setter, with positional VAR arguments."""
        if not blobs or not arity:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not value or value >= blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x20:
            return None
        count, cursor = compressed(cursor + 1, end)
        if count != parameters:
            return None
        if setter:
            if cursor >= end or number('B', cursor) != 0x01:  # VOID
                return None
            cursor += 1
        if integer_index:
            # Exact getter VAR return and Int32 index. The caller proves
            # the one-parameter nominal collection; reject all modifiers.
            if setter or count != 1 or cursor >= end or number('B', cursor) != 0x13:
                return None
            position, cursor = compressed(cursor + 1, end)
            return position if position < arity and cursor + 1 == end and number('B', cursor) == 0x08 else None
        positions = []
        for _ in range(count + (0 if setter else 1)):
            if cursor >= end or number('B', cursor) != 0x13:
                return None
            position, cursor = compressed(cursor + 1, end)
            if position >= arity:
                return None
            positions.append(position)
        return tuple(positions) if cursor == end else None

    def concrete_list_array_signature(at, arity):
        """Exact public ordinary List<T>.ToArray() result VAR0[]."""
        if not blobs or arity != 1:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or length != 5:
            return None
        return 0 if bytes(data[cursor:end]) == b'\x20\x00\x1d\x13\x00' else None

    def concrete_list_action_signature(at, arity):
        """Exact List<T>.ForEach(Action<T>) ordinary instance method signature."""
        if not blobs or arity != 1:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x20:
            return None
        count, cursor = compressed(cursor + 1, end)
        if count != 1 or cursor + 3 > end or bytes(data[cursor:cursor + 3]) != b'\x01\x15\x12':
            return None
        encoded, cursor = compressed(cursor + 3, end)
        count, cursor = compressed(cursor, end)
        if (type_name(encoded) != 'System.Action' + chr(96) + '1' or count != 1 or
                cursor >= end or number('B', cursor) != 0x13):
            return None
        slot, cursor = compressed(cursor + 1, end)
        return 0 if slot == 0 and cursor == end else None

    def generic_linq_member_signature(at, arity, name):
        """Verify exact standard collection predicate / ILookup indexer VAR slots."""
        if not blobs or arity != (1 if name == 'Contains' else 2):
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not value or value >= blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x20:
            return None
        count, cursor = compressed(cursor + 1, end)
        if count != 1 or cursor >= end:
            return None
        if name in ('ContainsKey', 'Contains'):
            if number('B', cursor) != 0x02:
                return None
            cursor += 1
            result = 0
        else:
            if cursor + 2 > end or number('B', cursor) != 0x15 or number('B', cursor + 1) != 0x12:
                return None
            encoded, cursor = compressed(cursor + 2, end)
            count, cursor = compressed(cursor, end)
            if (type_name(encoded) != 'System.Collections.Generic.IEnumerable' + chr(96) + '1' or
                    count != 1 or cursor >= end or number('B', cursor) != 0x13):
                return None
            slot, cursor = compressed(cursor + 1, end)
            if slot != 1:
                return None
            result = (0, 1)
        if cursor >= end or number('B', cursor) != 0x13:
            return None
        slot, cursor = compressed(cursor + 1, end)
        return result if slot == 0 and cursor == end else None

    def generic_zero_return(at, arity):
        """Exact default instance method returning a closed generic VAR projection."""
        if not blobs or not arity:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not value or value >= blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor + 2 > end or number('B', cursor) != 0x20:
            return None
        count, cursor = compressed(cursor + 1, end)
        if count or cursor + 2 > end or number('B', cursor) != 0x15 or number('B', cursor + 1) != 0x12:
            return None
        encoded, cursor = compressed(cursor + 2, end)
        name = type_name(encoded)
        count, cursor = compressed(cursor, end)
        if not name or not 0 < count <= 16 or not name.endswith(chr(96) + str(count)):
            return None
        slots = []
        for _ in range(count):
            if cursor >= end or number('B', cursor) != 0x13:
                return None
            slot, cursor = compressed(cursor + 1, end)
            if slot >= arity:
                return None
            slots.append(slot)
        return (name, tuple(slots)) if cursor == end else None

    def generic_dictionary_projection(at, name):
        """Exact standard ConcurrentDictionary projection return, including nested pair slots."""
        collection = 'System.Collections.Generic.ICollection' + chr(96) + '1'
        enumerator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        if name in ('Values', 'Keys'):
            expected = collection, (1 if name == 'Values' else 0,)
            return expected if generic_zero_return(at, 2) == expected else None
        if name != 'GetEnumerator' or not blobs:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not value or value >= blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x20:
            return None
        count, cursor = compressed(cursor + 1, end)
        if count or cursor + 2 > end or number('B', cursor) != 0x15 or number('B', cursor + 1) != 0x12:
            return None
        encoded, cursor = compressed(cursor + 2, end)
        count, cursor = compressed(cursor, end)
        if type_name(encoded) != enumerator or count != 1 or cursor + 2 > end or number('B', cursor) != 0x15 or number('B', cursor + 1) != 0x11:
            return None
        encoded, cursor = compressed(cursor + 2, end)
        count, cursor = compressed(cursor, end)
        if type_name(encoded) != pair or count != 2:
            return None
        for expected in (0, 1):
            if cursor >= end or number('B', cursor) != 0x13:
                return None
            slot, cursor = compressed(cursor + 1, end)
            if slot != expected:
                return None
        return (enumerator, ((pair, (0, 1)),)) if cursor == end else None

    def generic_dictionary_call_signature(at, name):
        """Exact standard dictionary TryGetValue(out VAR1) / GetOrAdd overload forms."""
        if not blobs or rows[7]:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not value or value >= blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end:
            return None
        convention = number('B', cursor)
        if convention not in (0x20, 0x30):
            return None
        cursor += 1
        generic = 0
        if convention == 0x30:
            generic, cursor = compressed(cursor, end)
        count, cursor = compressed(cursor, end)
        if cursor >= end:
            return None

        def slot(kind, expected):
            nonlocal cursor
            if cursor >= end or number('B', cursor) != kind:
                return False
            value, cursor = compressed(cursor + 1, end)
            return value == expected

        def delegate(arity, slots):
            nonlocal cursor
            if cursor + 2 > end or number('B', cursor) != 0x15 or number('B', cursor + 1) != 0x12:
                return False
            encoded, cursor = compressed(cursor + 2, end)
            size, cursor = compressed(cursor, end)
            return (type_name(encoded) == 'System.Func' + chr(96) + str(arity) and size == arity and
                    all(slot(kind, index_) for kind, index_ in slots))

        if name == 'TryGetValue':
            if generic or count != 2 or number('B', cursor) != 0x02:
                return None
            cursor += 1
            if not slot(0x13, 0) or cursor >= end or number('B', cursor) != 0x10:
                return None
            cursor += 1
            if not slot(0x13, 1):
                return None
            result = (0, 1)
        elif name == 'GetOrAdd':
            if not slot(0x13, 1) or not slot(0x13, 0):
                return None
            if generic == 0 and count == 2 and cursor < end:
                if number('B', cursor) == 0x13:
                    if not slot(0x13, 1):
                        return None
                    result = 'value'
                else:
                    if not delegate(2, ((0x13, 0), (0x13, 1))):
                        return None
                    result = 'factory'
            elif generic == 1 and count == 3:
                if not delegate(3, ((0x13, 0), (0x1e, 0), (0x13, 1))) or not slot(0x1e, 0):
                    return None
                result = 'factory_arg'
            else:
                return None
        else:
            return None
        if cursor != end:
            return None
        # ByRef encodes ref/out alike. Parameter flags prove the actual out
        # slot, and exclude optional/in parameters on every overload.
        row = (at - offsets[6]) // sizes[6] + 1
        start = integer(at + 8 + string_size + blob_size, index(8))
        limit = (integer(at + sizes[6] + 8 + string_size + blob_size, index(8))
                 if row < rows[6] else rows[8] + 1)
        if not 1 <= start <= limit <= rows[8] + 1:
            return None
        flags = {}
        for parameter in range(start, limit):
            entry = offsets[8] + (parameter - 1) * sizes[8]
            sequence = number('H', entry + 2)
            if sequence and (sequence in flags or sequence > count):
                return None
            if sequence:
                flags[sequence] = number('H', entry)
        if set(flags) != set(range(1, count + 1)):
            return None
        if any(flags[i] & (1 | 2 | 0x10) != (2 if name == 'TryGetValue' and i == 2 else 0)
               for i in flags):
            return None
        return result

    def static_linq_cast_signature(at, row, owner):
        """Public unconstrained Cast<TResult>(known sequence) with exact MVAR0 return."""
        shapes = {
            'System.Linq.Enumerable': ('System.Collections.IEnumerable', 'System.Collections.Generic.IEnumerable' + chr(96) + '1'),
            'System.Linq.Queryable': ('System.Linq.IQueryable', 'System.Linq.IQueryable' + chr(96) + '1'),
            'System.Linq.ParallelEnumerable': ('System.Linq.ParallelQuery', 'System.Linq.ParallelQuery' + chr(96) + '1'),
            'System.Data.EnumerableRowCollectionExtensions': ('System.Data.EnumerableRowCollection', 'System.Data.EnumerableRowCollection' + chr(96) + '1'),
        }
        expected = shapes.get(owner)
        if not expected or not blobs or not unconstrained_method_slots(row, 1):
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x10:
            return None
        arity, cursor = compressed(cursor + 1, end)
        count, cursor = compressed(cursor, end)
        if arity != 1 or count != 1 or cursor + 2 > end or (number('B',cursor),number('B',cursor+1)) != (0x15,0x12):
            return None
        encoded, cursor = compressed(cursor + 2, end)
        if type_name(encoded) != expected[1]:
            return None
        generic_count, cursor = compressed(cursor, end)
        if generic_count != 1 or cursor >= end or number('B', cursor) != 0x1e:
            return None
        slot, cursor = compressed(cursor + 1, end)
        if slot != 0 or cursor >= end or number('B', cursor) != 0x12:
            return None
        encoded, cursor = compressed(cursor + 1, end)
        return expected if cursor == end and type_name(encoded) == expected[0] else None

    def static_callback_first_argument(at):
        """One target argument can only match a known static first formal."""
        if not blobs:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end:
            return None
        convention = number('B', cursor)
        cursor += 1
        if convention == 0x10:
            # Generic zero-argument overloads cannot accept this argument.
            _, cursor = compressed(cursor, end)
            count, cursor = compressed(cursor, end)
            return (0, '') if count == 0 else None
        if convention != 0:
            return None
        count, cursor = compressed(cursor, end)
        if not count:
            return 0, ''
        if cursor >= end:
            return None
        kind = number('B', cursor)
        cursor += 1
        if kind in (0x11, 0x12):
            _, cursor = compressed(cursor, end)
        elif kind not in (0x01, 0x1c, 0x0e):
            return None
        if cursor >= end:
            return None
        first = number('B', cursor)
        cursor += 1
        if first == 0x0e:
            return count, 'string'
        if first != 0x12:
            return None
        encoded, cursor = compressed(cursor, end)
        name = type_name(encoded)
        return (count, '@external::' + name) if name in (
            'System.Type', 'System.AppDomain', 'System.ActivationContext') else None

    def string_span_implicit_signature(at):
        """Exact static String -> ReadOnlySpan<char> conversion signature."""
        if not blobs:
            return False
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return False
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x00:
            return False
        count, cursor = compressed(cursor + 1, end)
        if (count != 1 or cursor + 2 > end or
                (number('B', cursor), number('B', cursor + 1)) != (0x15, 0x11)):
            return False
        encoded, cursor = compressed(cursor + 2, end)
        if type_name(encoded) != 'System.ReadOnlySpan' + chr(96) + '1':
            return False
        arity, cursor = compressed(cursor, end)
        # Generic value-type return with exactly one CHAR slot, then STRING.
        return (arity == 1 and cursor + 2 == end and
                (number('B', cursor), number('B', cursor + 1)) == (0x03, 0x0e))

    def method_signature(at, vector=False, zero_only=False, allow_void=False, static=False, native_scalar=False):
        """Decode a default instance signature with scalar/nominal types."""
        if not blobs:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not value or value >= blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end:
            raise ValueError('Invalid CLI method signature.')
        # Default instance convention; reject generic, vararg, explicit-this, etc.
        if number('B', cursor) != (0x00 if static else 0x20):
            return None
        count, cursor = compressed(cursor + 1, end)
        if count > 32 or zero_only and count or cursor >= end:
            return None
        if zero_only and number('B', cursor) == 0x01:  # exact void return
            return ('void', ()) if cursor + 1 == end else None
        if vector:
            if number('B', cursor) != 0x1d:
                return None
            cursor += 1
        primitives = {0x02: 'bool', 0x03: 'char', 0x04: 'sbyte', 0x05: 'byte',
                      0x06: 'short', 0x07: 'ushort', 0x08: 'int', 0x09: 'uint',
                      0x0a: 'long', 0x0b: 'ulong', 0x0c: 'float', 0x0d: 'double',
                      0x0e: 'string', 0x1c: 'object'}
        if native_scalar:
            # Native integer is distinct from int/long. Decode it only
            # for complete overload inventories that explicitly support it.
            primitives.update({0x18: 'nint', 0x19: 'nuint'})

        def read_type():
            nonlocal cursor
            if cursor >= end:
                return None
            kind = number('B', cursor)
            cursor += 1
            if kind in primitives:
                return primitives[kind]
            if kind in (0x11, 0x12):
                encoded, cursor = compressed(cursor, end)
                name = type_name(encoded)
                return {'System.String': 'string', 'System.Object': 'object',
                        'System.Decimal': 'decimal'}.get(name, '@external::' + name if name else None)
            return None

        if allow_void and not vector and number('B', cursor) == 0x01:
            cursor += 1
            element = 'void'
        else:
            element = read_type()
        if not element:
            return None
        arguments = []
        for _ in range(count):
            value = read_type()
            if not value:
                return None
            arguments.append(value)
        return (element, tuple(arguments)) if cursor == end else None

    def base64_signature(at):
        """Prove the one-input byte vector overload and string-returning competitors."""
        if not blobs:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0:
            return None
        count, cursor = compressed(cursor + 1, end)
        if not 1 <= count <= 32 or cursor >= end or number('B', cursor) != 0x0e:
            return None
        cursor += 1
        if count == 1:
            return 1 if cursor + 2 == end and bytes(data[cursor:end]) == b'\x1d\x05' else None
        # All other public overloads return string and take more than one
        # formal. Their return cannot change the exact byte[] call's shape.
        return count if cursor < end else None

    split_param_array_attributes = None

    def string_split_char_form(at, row):
        """Decode every public String.Split vector overload; prove one-char applicability."""
        if not blobs or rows[7] or extension_methods is None:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x20:
            return None
        count, cursor = compressed(cursor + 1, end)
        if not 1 <= count <= 3 or cursor + 2 > end or bytes(data[cursor:cursor + 2]) != b'\x1d\x0e':
            return None
        cursor += 2
        formals = []
        for _ in range(count):
            if cursor >= end:
                return None
            kind = number('B', cursor)
            cursor += 1
            if kind == 0x1d:
                if cursor >= end or number('B', cursor) not in (0x03, 0x0e):
                    return None
                formals.append('char[]' if number('B', cursor) == 0x03 else 'string[]')
                cursor += 1
            elif kind in (0x03, 0x08, 0x0e):
                formals.append({0x03: 'char', 0x08: 'int', 0x0e: 'string'}[kind])
            elif kind == 0x15:
                if cursor >= end or number('B', cursor) != 0x11:
                    return None
                encoded, cursor = compressed(cursor + 1, end)
                slots, cursor = compressed(cursor, end)
                if (type_name(encoded) != 'System.ReadOnlySpan' + chr(96) + '1' or slots != 1 or
                        cursor >= end or number('B', cursor) != 0x03):
                    return None
                cursor += 1
                formals.append('readonly_span_char')
            elif kind == 0x11:
                encoded, cursor = compressed(cursor, end)
                if type_name(encoded) != 'System.StringSplitOptions':
                    return None
                formals.append('options')
            else:
                return None
        if cursor != end or formals[0] not in ('char', 'char[]', 'string', 'string[]', 'readonly_span_char') or any(
                value not in ('int', 'options') for value in formals[1:]):
            return None
        start = integer(at + 8 + string_size + blob_size, index(8))
        limit = (integer(at + sizes[6] + 8 + string_size + blob_size, index(8))
                 if row < rows[6] else rows[8] + 1)
        if not 1 <= start <= limit <= rows[8] + 1:
            return None
        parameters = {}
        for param in range(start, limit):
            entry = offsets[8] + (param - 1) * sizes[8]
            sequence = number('H', entry + 2)
            flags = number('H', entry)
            if sequence > count or sequence in parameters or sequence and flags & (1 | 2):
                return None
            parameters[sequence] = (param, flags)
        if set(parameters) - {0} != set(range(1, count + 1)):
            return None
        applicable = formals[0] == 'char' and all(
            parameters[i][1] & 0x1010 == 0x1010 for i in range(2, count + 1))
        if formals == ['char[]']:
            nonlocal split_param_array_attributes
            if split_param_array_attributes is None:
                split_param_array_attributes = set()
                for index_ in range(rows[12]):
                    ca = offsets[12] + index_ * sizes[12]
                    parent = integer(ca, ca_parent_width)
                    if parent & 31 == 4 and attribute_constructor(integer(ca + ca_parent_width, ca_type_width)) == (
                            'System.ParamArrayAttribute', '.ctor'):
                        split_param_array_attributes.add(parent >> 5)
            applicable = parameters[1][0] in split_param_array_attributes
        return tuple(formals), applicable

    def string_trim_signature(at):
        """Exact ordinary String.Trim result and its only supported CLR formals."""
        if not blobs:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x20:
            return None
        count, cursor = compressed(cursor + 1, end)
        if cursor >= end or number('B', cursor) != 0x0e:  # STRING
            return None
        cursor += 1
        if count == 0 and cursor == end:
            return ()
        if count != 1:
            return None
        if cursor + 1 == end and number('B', cursor) == 0x03:
            return ('char',)
        if cursor + 2 == end and (number('B', cursor), number('B', cursor + 1)) == (0x1d, 0x03):
            return ('char[]',)
        return None

    parameter_attributes = None

    def append_format_formals(at):
        """The exact desktop StringBuilder.AppendFormat CLR overload shapes."""
        if not blobs:
            return None
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x20:
            return None
        count, cursor = compressed(cursor + 1, end)
        if count not in (2, 3, 4, 5) or cursor >= end or number('B', cursor) != 0x12:
            return None
        encoded, cursor = compressed(cursor + 1, end)
        if type_name(encoded) != 'System.Text.StringBuilder':
            return None
        formals = []
        for _ in range(count):
            if cursor >= end:
                return None
            kind = number('B', cursor)
            cursor += 1
            if kind == 0x0e:
                formals.append('string')
            elif kind == 0x1c:
                formals.append('object')
            elif kind == 0x1d and cursor < end and number('B', cursor) == 0x1c:
                formals.append('object[]')
                cursor += 1
            elif kind == 0x12:
                encoded, cursor = compressed(cursor, end)
                if type_name(encoded) != 'System.IFormatProvider':
                    return None
                formals.append('@external::System.IFormatProvider')
            else:
                return None
        return tuple(formals) if cursor == end else None

    def required_instance_formals(row, append_format=None, static=False, native_scalar=False, protected=False, known_signature=None):
        """Exact ordinary public signature with no omittable formals."""
        if rows[7]:
            return None
        at = offsets[6] + (row - 1) * sizes[6]
        flags = number('H', at + 6)
        if flags & 7 not in ((6, 4) if protected else (6,)) or bool(flags & 0x10) != static or flags & 0x800:
            return None
        signature = (known_signature if known_signature is not None else
                     ('@external::System.Text.StringBuilder', append_format) if append_format else
                     method_signature(at, allow_void=True, static=static, native_scalar=native_scalar))
        if not signature:
            return None
        count = len(signature[1])
        # No vector/ref/generic/TypeSpec parameter is accepted by this decoder.
        # Nominal C#13 params collections can still be encoded as a simple
        # CLI class/value type. Reject attributed formals rather than infer
        # whether unfamiliar attributes allow omitted arguments.
        start = integer(at + 8 + string_size + blob_size, index(8))
        limit = (integer(at + sizes[6] + 8 + string_size + blob_size, index(8))
                 if row < rows[6] else rows[8] + 1)
        if not 1 <= start <= limit <= rows[8] + 1:
            return None
        nonlocal parameter_attributes
        if count and parameter_attributes is None:
            width = coded(5, (6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17, 26, 27, 32, 35, 38, 39, 40, 42, 44, 43))
            parameter_attributes = set()
            for index_ in range(rows[12]):
                parent = integer(offsets[12] + index_ * sizes[12], width)
                if parent & 31 == 4:  # HasCustomAttribute.Param
                    parameter_attributes.add(parent >> 5)
        seen = set()
        for param in range(start, limit):
            entry = offsets[8] + (param - 1) * sizes[8]
            sequence = number('H', entry + 2)
            if sequence > count or sequence in seen:
                return None
            seen.add(sequence)
            if sequence and (number('H', entry) & (1 | 2 | 0x10 | 0x1000 | 0x2000) or
                             param in parameter_attributes and not (
                                 append_format and sequence == count and append_format[-1] == 'object[]')):
                return None
        return count if seen - {0} == set(range(1, count + 1)) else None

    def regex_match_form(at, row):
        # Keep the full public static and instance overload family; an
        # exact one-string instance call is applicable only when every
        # remaining declaration has a distinct required parameter count.
        static = bool(number('H', at + 6) & 0x10)
        signature = framework_static_signature(at, row, instance=not static)
        if not signature or signature[:2] != (0, 'System.Text.RegularExpressions.Match'):
            return None
        formals = signature[2]
        start = integer(at + 8 + string_size + blob_size, index(8))
        limit = (integer(at + sizes[6] + 8 + string_size + blob_size, index(8))
                 if row < rows[6] else rows[8] + 1)
        parameters = {}
        for param in range(start, limit):
            entry = offsets[8] + (param - 1) * sizes[8]
            sequence = number('H', entry + 2)
            if sequence and number('H', entry) & (1 | 2 | 0x10 | 0x1000 | 0x2000):
                return None
            parameters[param] = sequence
        for index_ in range(rows[12]):
            ca = offsets[12] + index_ * sizes[12]
            parent = integer(ca, ca_parent_width)
            param = parent >> 5
            if parent & 31 != 4 or param not in parameters or not parameters[param]:
                continue
            if (not static or parameters[param] != 2 or
                    attribute_constructor(integer(ca + ca_parent_width, ca_type_width)) != (
                        'System.Diagnostics.CodeAnalysis.StringSyntaxAttribute', '.ctor')):
                return None
        return static, formals

    def encoding_getbytes_form(at, row):
        """Classify every Encoding.GetBytes declaration by exact one-argument applicability."""
        if not blobs or rows[5] or rows[7]:
            return None
        flags = number('H', at + 6)
        # No generic/vararg/static/special method or omitted parameter may
        # participate in the one-string overload proof.
        value = integer(at + 8 + string_size, blob_size)
        if not 0 < value < blobs_size or flags & (0x10 | 0x800):
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x20:
            return None
        count, cursor = compressed(cursor + 1, end)
        if not 1 <= count <= 32 or cursor >= end or not unconstrained_method_slots(row, 0):
            return None
        # The explicit count excludes wider signatures only if every
        # formal is required and no parameter attribute can encode params.
        start = integer(at + 8 + string_size + blob_size, index(8))
        limit = (integer(at + sizes[6] + 8 + string_size + blob_size, index(8))
                 if row < rows[6] else rows[8] + 1)
        if not 1 <= start <= limit <= rows[8] + 1:
            return None
        nonlocal parameter_attributes
        if parameter_attributes is None:
            width = coded(5, (6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17, 26, 27, 32, 35, 38, 39, 40, 42, 44, 43))
            parameter_attributes = set()
            for index_ in range(rows[12]):
                parent = integer(offsets[12] + index_ * sizes[12], width)
                if parent & 31 == 4:
                    parameter_attributes.add(parent >> 5)
        seen = set()
        for param in range(start, limit):
            entry = offsets[8] + (param - 1) * sizes[8]
            sequence = number('H', entry + 2)
            if sequence > count or sequence in seen:
                return None
            seen.add(sequence)
            if sequence and (number('H', entry) & (1 | 2 | 0x10 | 0x1000 | 0x2000) or
                             param in parameter_attributes):
                return None
        if seen - {0} != set(range(1, count + 1)):
            return None
        if count > 1:
            return 'wider'
        if flags & 7 != 6:
            return None
        exact = bytes(data[cursor:end])
        if exact == b'\x1d\x05\x0e':
            return 'string'
        if exact == b'\x1d\x05\x1d\x03':
            return 'char_array'
        return None

    def static_field_value(at, string_empty=False):
        """Decode the exact field type of a public static non-generic nominal field."""
        if not blobs:
            return None
        value = integer(at + 2 + string_size, blob_size)
        if not value or value >= blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor >= end or number('B', cursor) != 0x06:
            return None
        if string_empty and cursor + 2 == end and number('B', cursor + 1) == 0x0e:
            return '@external::System.String'
        if cursor + 2 >= end or number('B', cursor + 1) not in (0x11, 0x12):
            return None
        encoded, cursor = compressed(cursor + 2, end)
        name = type_name(encoded)
        return '@external::' + name if name and cursor == end else None

    def concrete_interface_ancestry(encoded):
        """Decode a complete closed generic interface TypeSpec, never a VAR."""
        tag, row = encoded & 3, encoded >> 2
        if tag != 2 or not 1 <= row <= rows[27] or not blobs:
            return None
        value = integer(offsets[27] + (row - 1) * sizes[27], blob_size)
        if not 0 < value < blobs_size:
            return None
        length, cursor = compressed(blobs + value, blobs + blobs_size)
        end = cursor + length
        if end > blobs + blobs_size or cursor + 2 > end or (
                number('B',cursor), number('B',cursor+1)) != (0x15,0x12):
            return None
        primitives = {2:'#bool',3:'#char',4:'#sbyte',5:'#byte',6:'#short',7:'#ushort',
                      8:'#int',9:'#uint',10:'#long',11:'#ulong',12:'#float',13:'#double',
                      14:'#string',28:'#object'}

        def decode(depth):
            nonlocal cursor
            if depth > 8 or cursor >= end:
                return None
            kind = number('B', cursor)
            cursor += 1
            if kind in primitives:
                return primitives[kind]
            if kind in (0x11,0x12):
                token, cursor = compressed(cursor, end)
                name = type_name(token)
                return 'external::' + name if name and chr(96) not in name else None
            if kind != 0x15 or cursor >= end or number('B', cursor) not in (0x11,0x12):
                return None
            token, cursor = compressed(cursor + 1, end)
            name = type_name(token)
            count, cursor = compressed(cursor, end)
            if not name or not 1 <= count <= 16 or not name.endswith(chr(96) + str(count)):
                return None
            arguments = [decode(depth + 1) for _ in range(count)]
            return 'external::' + name + '<' + ','.join(arguments) + '>' if all(arguments) else None

        result = decode(0)
        return result if result and cursor == end else None

    interfaces, generic_interfaces, concrete_interfaces = {}, {}, {}
    for i in range(rows[9]):
        at = offsets[9] + i * sizes[9]
        owner = integer(at, index(2))
        encoded = integer(at + index(2), type_size)
        interface = type_name(encoded)
        if owner:
            interfaces.setdefault(owner, []).append(interface)
            generic = generic_ancestry(encoded)
            if generic:
                generic_interfaces.setdefault(owner, []).append(generic)
            elif interface is None and ('Cast' in member_names or 'Where' in member_names):
                concrete = concrete_interface_ancestry(encoded)
                if concrete:
                    concrete_interfaces.setdefault(owner, []).append(concrete)
    # Exact EventMap/Event and MethodSemantics associations; accessor-like
    # method names alone are not an event declaration. EventPtr indirection
    # is outside this restricted proof.
    event_rows, event_accessors = {}, {}
    if member_names and not rows[19]:
        maps = []
        for j in range(rows[18]):
            at = offsets[18] + j * sizes[18]
            maps.append((integer(at, index(2)), integer(at + index(2), index(20))))
        if (len({owner for owner, _ in maps}) == len(maps) and
                all(1 <= owner <= rows[2] and 1 <= start <= rows[20] + 1 for owner, start in maps) and
                all(a[1] <= b[1] for a, b in zip(maps, maps[1:]))):
            for j, (owner, start) in enumerate(maps):
                end = maps[j + 1][1] if j + 1 < len(maps) else rows[20] + 1
                for event in range(start, end):
                    at = offsets[20] + (event - 1) * sizes[20]
                    name = string(integer(at + 2, string_size))
                    nominal = type_name(integer(at + 2 + string_size, type_size))
                    if name in member_names and nominal:
                        event_rows[event] = owner, name, nominal
            for j in range(rows[24]):
                at = offsets[24] + j * sizes[24]
                flags = number('H', at)
                method_row = integer(at + 2, index(6))
                association = integer(at + 2 + index(6), coded(1, (20, 23)))
                if association & 1 or association >> 1 not in event_rows:
                    continue
                if flags in (8, 16):
                    event_accessors.setdefault(association >> 1, {}).setdefault(flags, []).append(method_row)
    events_by_owner = {}
    for event, (owner, name, nominal) in event_rows.items():
        events_by_owner.setdefault(owner, {}).setdefault(name, []).append((event, nominal))

    # A nominal property with exactly one public instance getter and
    # no same-name method/field is not itself an invocable member. Require
    # actual PropertyMap/Property/MethodSemantics evidence, not accessor names.
    properties_by_owner, property_accessors, static_property_types = {}, {}, {}
    if member_names and not rows[22]:
        maps = []
        for j in range(rows[21]):
            at = offsets[21] + j * sizes[21]
            maps.append((integer(at, index(2)), integer(at + index(2), index(23))))
        property_rows = set()
        if (len({owner for owner, _ in maps}) == len(maps) and
                all(1 <= owner <= rows[2] and 1 <= start <= rows[23] + 1 for owner, start in maps) and
                all(a[1] <= b[1] for a, b in zip(maps, maps[1:]))):
            for j, (owner, start) in enumerate(maps):
                end = maps[j + 1][1] if j + 1 < len(maps) else rows[23] + 1
                for prop in range(start, end):
                    at = offsets[23] + (prop - 1) * sizes[23]
                    name = string(integer(at + 2, string_size))
                    if name not in member_names and not (name == 'Item' and
                            definitions[owner] == 'System.Collections.Generic.IList' + chr(96) + '1'):
                        continue
                    # Count all same-name properties, including unsupported signatures.
                    nominal = None
                    value = integer(at + 2 + string_size, blob_size)
                    if blobs and 0 < value < blobs_size:
                        length, cursor = compressed(blobs + value, blobs + blobs_size)
                        end_blob = cursor + length
                        if (end_blob <= blobs + blobs_size and cursor + 2 < end_blob and
                                number('B', cursor) in (0x08, 0x28)):
                            convention = number('B', cursor)
                            count, cursor = compressed(cursor + 1, end_blob)
                            # An intrinsic string property is encoded with
                            # ELEMENT_TYPE_STRING, not a nominal TypeDefOrRef.
                            # Preserve the exact static signature for its
                            # associated getter proof below.
                            if (convention == 0x08 and count == 0 and cursor + 1 == end_blob and
                                    number('B', cursor) == 0x0e):
                                static_property_types[prop] = 'string'
                            if count == 0 and cursor < end_blob and number('B', cursor) in (0x11, 0x12):
                                encoded, cursor = compressed(cursor + 1, end_blob)
                                if cursor == end_blob:
                                    target = type_name(encoded)
                                    if target and target != 'System.Object':
                                        if convention == 0x28:
                                            nominal = '@external::' + target
                                        else:
                                            static_property_types[prop] = '@external::' + target
                    properties_by_owner.setdefault(owner, {}).setdefault(name, []).append((prop, nominal))
                    property_rows.add(prop)
            if property_rows:
                for j in range(rows[24]):
                    at = offsets[24] + j * sizes[24]
                    flags = number('H', at)
                    method_row = integer(at + 2, index(6))
                    association = integer(at + 2 + index(6), coded(1, (20, 23)))
                    prop = association >> 1
                    if association & 1 and prop in property_rows:
                        property_accessors.setdefault(prop, {}).setdefault(flags, []).append(method_row)

    def concrete_dictionary_projections(outer, nominal=False, list_single=False):
        """Prove exact nested Dictionary<K,V> or nominal class foreach patterns."""
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        list_type = 'System.Collections.Generic.List' + chr(96) + '1'
        if (details[outer][0] & 0x27 != 1 or
                (not nominal and (definitions[outer] != (list_type if list_single else dictionary) or
                                  type_name(details[outer][1]) != 'System.Object')) or
                not blobs or any(rows[index_] for index_ in (3, 5, 7, 19, 22))):
            return None

        children = {}
        for j in range(rows[41]):
            at = offsets[41] + j * sizes[41]
            child = integer(at, index(2))
            parent = integer(at + index(2), index(2))
            if (not 1 <= child < len(definitions) or not 1 <= parent < len(definitions) or
                    child == parent or child in children):
                return None
            children[child] = parent
        if outer in children:
            return None
        owner_width = coded(1, (2, 6))

        def type_slots(owner):
            return sorted(number('H', offsets[42] + j * sizes[42]) for j in range(rows[42])
                          if integer(offsets[42] + j * sizes[42] + 4, owner_width) == owner << 1)

        if type_slots(outer) != ([] if nominal else [0] if list_single else [0, 1]):
            return None

        def nested_type(name, base):
            found = [child for child, parent in children.items()
                     if parent == outer and definition_names[child] == name]
            if len(found) != 1:
                return None
            child = found[0]
            if (definitions[child] != name or details[child][0] & 0x27 != 2 or
                    type_name(details[child][1]) != base or type_slots(child) != ([0] if list_single else [0, 1])):
                return None
            return child

        # Examine all conflicting names on these two types, not just
        # the member-name filtered external catalog.
        def mapped_members(map_table, member_table, owner, name):
            maps = []
            for j in range(rows[map_table]):
                at = offsets[map_table] + j * sizes[map_table]
                maps.append((integer(at, index(2)), integer(at + index(2), index(member_table))))
            if (len({parent for parent, _ in maps}) != len(maps) or
                    any(not (1 <= parent <= rows[2] and 1 <= start <= rows[member_table] + 1)
                        for parent, start in maps) or
                    (rows[member_table] and (not maps or maps[0][1] != 1)) or
                    any(a[1] > b[1] for a, b in zip(maps, maps[1:]))):
                return None
            for j, (parent, start) in enumerate(maps):
                if parent == owner:
                    end = maps[j + 1][1] if j + 1 < len(maps) else rows[member_table] + 1
                    return [row for row in range(start, end) if name is None or string(integer(
                        offsets[member_table] + (row - 1) * sizes[member_table] + 2, string_size)) == name]
            return []

        def find_method(owner, name, getter=False):
            fields, methods = details[owner][2:]
            end_fields, end_methods = (details[owner + 1][2:] if owner + 1 < len(details)
                                       else (rows[4] + 1, rows[6] + 1))
            if not (1 <= fields <= end_fields <= rows[4] + 1 and
                    1 <= methods <= end_methods <= rows[6] + 1):
                return None
            if any(string(integer(offsets[4] + (row - 1) * sizes[4] + 2, string_size)) == name
                   for row in range(fields, end_fields)):
                return None
            if any(parent == owner and definition_names[child].split(chr(96))[0] == name
                   for child, parent in children.items()):
                return None
            if mapped_members(18, 20, owner, name) != []:
                return None
            actual = 'get_' + name if getter else name
            found = []
            for row in range(methods, end_methods):
                at = offsets[6] + (row - 1) * sizes[6]
                spelling = string(integer(at + 8, string_size))
                if getter and spelling == name:
                    return None
                if spelling == actual:
                    found.append((row, at))
            if len(found) != 1:
                return None
            row, at = found[0]
            flags = number('H', at + 6)
            if flags & 7 != 6 or flags & 0x10 or bool(flags & 0x800) != getter:
                return None
            properties = mapped_members(21, 23, owner, name)
            if properties is None:
                return None
            if getter:
                if len(properties) != 1:
                    return None
                prop = properties[0]
                if property_accessors.get(prop, {}) != {2: [row]}:
                    return None
                prop_at = offsets[23] + (prop - 1) * sizes[23]
                return at, prop_at
            return None if properties else at

        def generic_pair_signature(at, signature_offset, convention, target, local=None, value_type=True):
            value = integer(at + signature_offset, blob_size)
            if not 0 < value < blobs_size:
                return False
            length, cursor = compressed(blobs + value, blobs + blobs_size)
            end = cursor + length
            if (end > blobs + blobs_size or cursor + 4 > end or
                    number('B', cursor) != convention):
                return False
            count, cursor = compressed(cursor + 1, end)
            if count or cursor + 2 > end or data[cursor:cursor + 2] != (b'\x15\x11' if value_type else b'\x15\x12'):
                return False
            encoded, cursor = compressed(cursor + 2, end)
            if local is not None:
                if encoded != local << 2:
                    return False
            elif type_name(encoded) != target:
                return False
            count, cursor = compressed(cursor, end)
            return count == 2 and end - cursor == 4 and data[cursor:end] == b'\x13\x00\x13\x01'

        if list_single:
            enumerator = nested_type('Enumerator', 'System.ValueType')
            direct = find_method(outer, 'GetEnumerator') if enumerator else None
            move = find_method(enumerator, 'MoveNext') if enumerator else None
            current = find_method(enumerator, 'Current', getter=True) if enumerator else None
            if direct is None or move is None or current is None or method_signature(move, zero_only=True) != ('bool', ()):
                return None
            def signature_blob(at, offset):
                value = integer(at + offset, blob_size)
                if not 0 < value < blobs_size:
                    return None
                length, cursor = compressed(blobs + value, blobs + blobs_size)
                return bytes(data[cursor:cursor+length]) if cursor+length <= blobs+blobs_size else None
            # List<T>.GetEnumerator() returns exactly its own nested struct
            # Enumerator<T>; Current's MethodSemantics-associated getter and
            # property both use the same VAR0, not an interface approximation.
            value = integer(direct + 8 + string_size, blob_size)
            if not 0 < value < blobs_size:
                return None
            length, cursor = compressed(blobs + value, blobs + blobs_size)
            end = cursor + length
            if end > blobs+blobs_size or bytes(data[cursor:cursor+4]) != b'\x20\x00\x15\x11':
                return None
            encoded, cursor = compressed(cursor+4,end)
            count,cursor=compressed(cursor,end)
            if (encoded != enumerator << 2 or count != 1 or bytes(data[cursor:end]) != b'\x13\x00' or
                    signature_blob(current[0],8+string_size) != b'\x20\x00\x13\x00' or
                    signature_blob(current[1],2+string_size) != b'\x28\x00\x13\x00'):
                return None
            return {'ListForeachCurrent': 0}

        if nominal:
            # A complete direct public pattern beats interface and base
            # enumeration. Decode the return TypeDef itself, not the
            # unqualified spelling of a nested class.
            get_enumerator = find_method(outer, 'GetEnumerator')
            if get_enumerator is None:
                return None
            value = integer(get_enumerator + 8 + string_size, blob_size)
            if not 0 < value < blobs_size:
                return None
            length, cursor = compressed(blobs + value, blobs + blobs_size)
            end = cursor + length
            if end > blobs + blobs_size or bytes(data[cursor:cursor+3]) != b'\x20\x00\x12':
                return None
            encoded, cursor = compressed(cursor + 3, end)
            child = encoded >> 2
            if (cursor != end or encoded & 3 or children.get(child) != outer or
                    details[child][0] & 0x27 != 2 or type_slots(child) or
                    type_name(details[child][1]) != 'System.Object'):
                return None
            move_next = find_method(child, 'MoveNext')
            current = find_method(child, 'Current', getter=True)
            if move_next is None or current is None or method_signature(move_next, zero_only=True) != ('bool', ()):
                return None
            signature = method_signature(current[0], zero_only=True)
            properties = properties_by_owner.get(child, {}).get('Current', ())
            if (not signature or signature[1] or not signature[0].startswith('@external::') or
                    len(properties) != 1 or properties[0][1] != signature[0]):
                return None
            # The element type must be a visible, nongeneric top-level
            # nominal type (resolved separately against the full CLI catalog).
            if signature[0][11:] in definitions and any(
                    name == signature[0][11:] and (details[i][0] & 7 != 1 or i in children)
                    for i, name in enumerate(definitions) if i):
                return None
            if any(c in signature[0] for c in ('<', '[', chr(96), '+')):
                return None
            return {'ForeachCurrent': signature[0]}

        proofs = {}
        enumerator = nested_type('Enumerator', 'System.ValueType')
        if enumerator and {'GetEnumerator', 'Current'} <= set(member_names):
            get_enumerator = find_method(outer, 'GetEnumerator')
            move_next = find_method(enumerator, 'MoveNext')
            current = find_method(enumerator, 'Current', getter=True)
            if (get_enumerator is not None and move_next is not None and current is not None and
                    generic_pair_signature(get_enumerator, 8 + string_size, 0x20, None, enumerator) and
                    method_signature(move_next, zero_only=True) == ('bool', ()) and
                    generic_pair_signature(current[0], 8 + string_size, 0x20, pair) and
                    generic_pair_signature(current[1], 2 + string_size, 0x28, pair)):
                proofs['ForeachCurrent'] = pair, (0, 1)

        def nested_members(child):
            fields, methods = details[child][2:]
            end_fields, end_methods = (details[child + 1][2:] if child + 1 < len(details)
                                       else (rows[4] + 1, rows[6] + 1))
            if not (1 <= fields <= end_fields <= rows[4] + 1 and
                    1 <= methods <= end_methods <= rows[6] + 1):
                return None
            names = {definition_names[nested].split(chr(96))[0] for nested, parent in children.items()
                     if parent == child}
            for table_, start, end, offset in ((4, fields, end_fields, 2), (6, methods, end_methods, 8)):
                for row in range(start, end):
                    name = string(integer(offsets[table_] + (row - 1) * sizes[table_] + offset, string_size))
                    if not name:
                        return None
                    names.add(name)
                    if name.startswith(('get_', 'set_', 'add_', 'remove_')):
                        names.add(name.partition('_')[2])
            for map_, table_ in ((18, 20), (21, 23)):
                members = mapped_members(map_, table_, child, None)
                if members is None:
                    return None
                for row in members:
                    name = string(integer(offsets[table_] + (row - 1) * sizes[table_] + 2, string_size))
                    if not name:
                        return None
                    names.add(name)
            return tuple(sorted(names))

        for title, position in (('Keys', 0), ('Values', 1)):
            if title not in member_names:
                continue
            name = 'KeyCollection' if position == 0 else 'ValueCollection'
            child = nested_type(name, 'System.Object')
            getter = find_method(outer, title, getter=True)
            if not child or not getter:
                continue
            direct = interfaces.get(child, ())
            generic = generic_interfaces.get(child, ())
            known = {'System.Collections.Generic.' + kind + chr(96) + '1' for kind in
                     ('ICollection', 'IReadOnlyCollection', 'IEnumerable')}
            if (sum(base is None for base in direct) != len(generic) or
                    any(base not in (None, 'System.Collections.ICollection', 'System.Collections.IEnumerable')
                        for base in direct) or any(base not in known or slots != (position,)
                                                  for base, slots in generic) or
                    ('System.Collections.Generic.IEnumerable' + chr(96) + '1', (position,)) not in generic):
                continue
            names = nested_members(child)
            if (names is not None and
                    generic_pair_signature(getter[0], 8 + string_size, 0x20, None, child, value_type=False) and
                    generic_pair_signature(getter[1], 2 + string_size, 0x28, None, child, value_type=False)):
                proofs['Dictionary' + title] = position, names
        return proofs

    result = {}
    zero_overload_proofs, string_setter_proofs, append_format_proofs, static_predicate_proofs = {}, {}, {}, {}
    list_action_proofs, encoding_vector_proofs, image_stream_proofs = {}, {}, {}
    list_array_proofs = {}
    parallel_for_proofs = {}
    string_split_vector_proofs = {}
    nominal_rectangle_call_proofs = {}
    regex_match_proofs = {}
    static_array_foreach_proofs = {}
    protected_required_proofs = {}
    nominal_foreach_proofs = {}
    for i in range(1, len(definitions)):
        flags, base, fields, methods = details[i]
        if flags & 7 != 1:
            continue
        parent = type_name(base)
        # System.Enum is the abstract class base for enum value types,
        # not itself a value type (even though it derives from ValueType).
        kind = ('interface' if flags & 0x20 else 'struct' if parent in ('System.ValueType', 'System.Enum') and
                not (definitions[i] == 'System.Enum' and parent == 'System.ValueType' and flags & 0x80) else 'class')
        names, indexers, indexer_signatures, getters, overloads = set(), [], [], {}, {}
        generic_getters, generic_indexers, generic_setters, direct_names = {}, [], [], set()
        dictionary_projections = {}
        grouping_key_rows = []
        getter_counts, scalar_getters, scalar_overloads = {}, {}, {}
        zero_arity, non_method_names = {}, set()
        overload_rows, zero_candidates = {}, set()
        generic_enumerators = []
        generic_linq_members = []
        list_action_methods = []
        list_array_methods = []
        parallel_for_methods = []
        encoding_getbytes_methods = []
        image_from_stream_methods = []
        constructor_signatures = []
        generic_integer_indexers = []
        ilist_indexer_rows = []
        delegate_invokes = []
        subtraction_signatures = []
        checked_subtraction = False
        event_types = {}
        static_values, static_method_conflicts = {}, set()
        static_nominal_methods = []
        path_root_signatures, base64_signatures = [], []
        math_static_groups = {}
        static_callback_methods, append_format_methods, static_predicate_methods = [], [], []
        convert_string_methods = []
        static_cast_methods, static_oftype_methods = [], []
        simple_name = definitions[i].rsplit('+', 1)[-1].rsplit('.', 1)[-1].split(chr(96))[0]
        implicit_operator = False
        string_implicit_operators = []
        string_trim_overloads = []
        string_split_overloads = []
        regex_match_overloads = []
        _, separator, suffix = definitions[i].rpartition(chr(96))
        arity = int(suffix) if separator and suffix.isascii() and suffix.isdecimal() and len(suffix) <= 2 else 0
        if member_names:
            end_fields, end_methods = details[i + 1][2:] if i + 1 < len(details) else (rows[4] + 1, rows[6] + 1)
            if rows[3] or rows[5] or not (1 <= fields <= end_fields <= rows[4] + 1 and
                                           1 <= methods <= end_methods <= rows[6] + 1):
                raise ValueError('Unsupported CLI member lists.')
            for row in range(fields, end_fields):
                at = offsets[4] + (row - 1) * sizes[4]
                name = string(integer(at + 2, string_size))
                if arity and name == 'Item':
                    direct_names.add(name)
                if name in member_names:
                    names.add(name)
                    direct_names.add(name)
                    non_method_names.add(name)
                    rectangle_empty = kind == 'struct' and definitions[i] == 'System.Drawing.Rectangle' and name == 'Empty'
                    if not arity and (kind == 'class' or rectangle_empty):
                        field_flags = number('H', at)
                        static_values.setdefault(name, []).append(static_field_value(at,
                            definitions[i] == 'System.String' and name == 'Empty')
                            if field_flags & 7 == 6 and field_flags & 0x10 and
                            (not rectangle_empty or field_flags & 0x20) else None)
            for row in range(methods, end_methods):
                at = offsets[6] + (row - 1) * sizes[6]
                name = string(integer(at + 8, string_size))
                method_flags = number('H', at + 6)
                if (name == 'ToArray' and name in member_names and
                        definitions[i] == 'System.Collections.Generic.List' + chr(96) + '1'):
                    list_array_methods.append(concrete_list_array_signature(at, arity)
                                              if method_flags & 7 == 6 and not method_flags & (0x10 | 0x800) else None)
                if ((name == 'ContainsKey' and definitions[i] in
                     ('System.Collections.Generic.Dictionary' + chr(96) + '2',
                      'System.Collections.Generic.IDictionary' + chr(96) + '2')) or
                        (name == 'get_Item' and definitions[i] == 'System.Linq.ILookup' + chr(96) + '2') or
                        (name == 'Contains' and definitions[i] == 'System.Collections.Generic.HashSet' + chr(96) + '1')):
                    generic_linq_members.append((name, generic_linq_member_signature(at, arity, name)
                                                 if method_flags & 7 == 6 and not method_flags & 0x10 and
                                                 (name != 'Contains' or not method_flags & 0x800 and
                                                  required_instance_formals(row, known_signature=('bool', ('!0',))) == 1) else None))
                if name == 'ForEach' and name in member_names and definitions[i] == 'System.Collections.Generic.List' + chr(96) + '1':
                    list_action_methods.append(concrete_list_action_signature(at, arity)
                                               if method_flags & 7 == 6 and not method_flags & (0x10 | 0x800) else None)
                if name == 'GetBytes' and definitions[i] == 'System.Text.Encoding' and name in member_names:
                    encoding_getbytes_methods.append(encoding_getbytes_form(at, row))
                if name == 'FromStream' and definitions[i] == 'System.Drawing.Image' and name in member_names:
                    signature = method_signature(at, static=True) if (
                        method_flags & 7 == 6 and method_flags & 0x10 and not method_flags & 0x800) else None
                    image_from_stream_methods.append(signature if signature and
                        required_instance_formals(row, static=True) == len(signature[1]) else None)
                implicit_operator |= name in ('op_Implicit', 'op_CheckedImplicit')
                if (definitions[i] == 'System.String' and 'op_Implicit' in member_names and
                        name in ('op_Implicit', 'op_CheckedImplicit')):
                    string_implicit_operators.append(name == 'op_Implicit' and method_flags & 7 == 6 and
                                                     method_flags & 0x810 == 0x810 and string_span_implicit_signature(at))
                if name == 'AppendFormat' and name in member_names and definitions[i] == 'System.Text.StringBuilder':
                    formals = (append_format_formals(at) if method_flags & 7 == 6 and
                               not method_flags & (0x10 | 0x800) else None)
                    append_format_methods.append(formals if formals and
                        required_instance_formals(row, append_format=formals) == len(formals) else None)
                if name == 'Match' and name in member_names and definitions[i] == 'System.Text.RegularExpressions.Regex' and method_flags & 7 == 6:
                    regex_match_overloads.append(regex_match_form(at, row))
                if name == 'Split' and name in member_names and definitions[i] == 'System.String' and method_flags & 7 == 6:
                    string_split_overloads.append(string_split_char_form(at, row) if not method_flags & (0x10 | 0x800) else None)
                if name == 'Trim' and name in member_names and definitions[i] == 'System.String':
                    # Include every same-name declaration, even malformed,
                    # inaccessible, static or otherwise unsupported overloads.
                    string_trim_overloads.append(string_trim_signature(at) if (
                        method_flags & 7 == 6 and not method_flags & (0x10 | 0x800)) else None)
                checked_subtraction |= name == 'op_CheckedSubtraction'
                if name == 'op_Subtraction' and kind == 'struct' and 'op_Subtraction' in member_names:
                    subtraction_signatures.append(method_signature(at, static=True)
                                                  if method_flags & 7 == 6 and method_flags & 0x810 == 0x810 else None)
                if name == 'Cast' and name in member_names and definitions[i] in (
                        'System.Linq.Enumerable', 'System.Linq.Queryable', 'System.Linq.ParallelEnumerable',
                        'System.Data.EnumerableRowCollectionExtensions'):
                    static_cast_methods.append(static_linq_cast_signature(at, row, definitions[i])
                                               if method_flags & 7 == 6 and method_flags & 0x10 and not method_flags & 0x800 else None)
                if name == 'OfType' and name in member_names and definitions[i] in (
                        'System.Linq.Enumerable', 'System.Linq.Queryable', 'System.Linq.ParallelEnumerable'):
                    proof = static_linq_cast_signature(at, row, definitions[i])
                    # OfType has the same exact CLR return shape as Cast,
                    # but retains independent signature and collision proof.
                    signature = framework_static_signature(at, row) if proof else None
                    static_oftype_methods.append(proof if proof and signature == (
                        1, proof[1] + '<$0>', (proof[0],)) else None)
                if name == 'CreateInstance' and definitions[i] == 'System.Activator' and name in member_names:
                    # Inspect every same-name static overload, including
                    # multi-argument/params rows whose first formal still
                    # rejects an Action<object> callback.
                    first = (static_callback_first_argument(at)
                             if method_flags & 0x10 and not method_flags & 0x800 else None)
                    exact = (method_signature(at, static=True)
                             if first and first[0] == 1 and method_flags & 7 == 6 else None)
                    static_callback_methods.append((first, exact))
                if ((name == 'GetValue' and definitions[i] == 'System.Reflection.PropertyInfo') or (name == 'UrlEncode' and definitions[i] == 'System.Web.HttpUtility')) and name in member_names and method_flags & 7 == 6:
                    static_predicate_methods.append(framework_static_signature(at, row, instance=name=='GetValue'))
                if name == 'IsDefined' and definitions[i] == 'System.Attribute' and name in member_names and method_flags & 7 == 6:
                    static_predicate_methods.append(framework_static_signature(at, row))
                if name == 'ToInt32' and definitions[i] == 'System.Convert' and name in member_names and method_flags & 7 == 6:
                    static_predicate_methods.append(framework_static_signature(at, row))
                if name == 'ToString' and definitions[i] == 'System.Convert' and name in member_names:
                    # Account for every same-name ordinary static MethodDef.
                    # The result proof does not emit the inner call or guess
                    # nominal/provider applicability.
                    convert_string_methods.append(framework_static_signature(at,row)
                        if method_flags & 7 == 6 and method_flags & 0x10 and not method_flags & 0x1800 else None)
                if name == 'NewGuid' and definitions[i] == 'System.Guid' and name in member_names:
                    static_nominal_methods.append(method_signature(at, static=True, zero_only=True)
                                                  if method_flags & 7 == 6 and method_flags & 0x10 and
                                                  not method_flags & 0x800 else None)
                if name == 'ToBase64String' and definitions[i] == 'System.Convert' and name in member_names:
                    if method_flags & 7 == 6:
                        base64_signatures.append(base64_signature(at) if method_flags & 0x10 and
                                                 not method_flags & 0x800 else None)
                if definitions[i] == 'System.Math' and name in member_names and method_flags & 7 == 6:
                    proof = (method_signature(at, static=True, native_scalar=True) if method_flags & 0x10 and
                             not method_flags & 0x800 else None)
                    if not proof or required_instance_formals(row, static=True, native_scalar=True) != len(proof[1]):
                        proof = None
                    math_static_groups.setdefault(name, []).append(proof)
                if name == 'GetPathRoot' and definitions[i] == 'System.IO.Path' and name in member_names:
                    if method_flags & 7 == 6 and method_flags & 0x10 and not method_flags & 0x800:
                        path_root_signatures.append(method_signature(at, static=True))
                if name == 'Invoke' and parent == 'System.MulticastDelegate' and not arity:
                    delegate_invokes.append(method_signature(at, allow_void=True)
                                            if method_flags & 7 == 6 and not method_flags & (0x10 | 0x800) else None)
                if name == '.ctor' and simple_name in member_names and kind == 'class':
                    # All declared constructors participate. A private,
                    # unsupported or competing signature blocks a unique proof.
                    constructor = (method_signature(at, allow_void=True)
                                   if method_flags & 7 == 6 and method_flags & 0x1800 == 0x1800 and
                                   not method_flags & 0x10 else None)
                    constructor_signatures.append(constructor)
                prefix, _, member = name.partition('_')
                if prefix in ('get', 'set', 'add', 'remove') and member in member_names:
                    non_method_names.add(member)
                if definitions[i] == 'System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2':
                    projection = name[4:] if name in ('get_Values', 'get_Keys') else name
                    if projection in ('Values', 'Keys', 'GetEnumerator', 'TryGetValue', 'GetOrAdd') and projection in member_names:
                        getter = projection in ('Values', 'Keys')
                        proof = None
                        if method_flags & 7 == 6 and not method_flags & 0x10 and bool(method_flags & 0x800) == getter:
                            proof = (generic_dictionary_call_signature(at, projection) if projection in ('TryGetValue', 'GetOrAdd')
                                     else generic_dictionary_projection(at, projection))
                        dictionary_projections.setdefault(projection, []).append((row, proof))
                if name.startswith('get_') and name[4:] in member_names:
                    getter_counts[name[4:]] = getter_counts.get(name[4:], 0) + 1
                    if not arity and kind == 'class':
                        signature = (method_signature(at, zero_only=True, static=True)
                                     if method_flags & 7 == 6 and method_flags & 0x810 == 0x810 else None)
                        nominal = signature[0] if signature and signature[0].startswith('@external::') else None
                        if signature == ('string', ()):
                            # Require Property/MethodSemantics identity, not
                            # an arbitrary method named get_X or an instance getter.
                            entries = properties_by_owner.get(i, {}).get(name[4:], ())
                            if len(entries) == 1:
                                prop = entries[0][0]
                                accessors = property_accessors.get(prop, {})
                                if (static_property_types.get(prop) == 'string' and
                                        set(accessors) == {2} and accessors[2] == [row]):
                                    nominal = '@external::System.String'
                        static_values.setdefault(name[4:], []).append(nominal)
                if arity and name == 'Item':
                    direct_names.add(name)
                if arity and (name.startswith('get_') or name == 'set_Item'):
                    public_instance = method_flags & 7 == 6 and method_flags & 0x800 and not method_flags & 0x10
                    if name == 'get_Item':
                        signature = generic_accessor_signature(at, arity, 1) if public_instance else None
                        generic_indexers.append(signature)
                        generic_integer_indexers.append(generic_accessor_signature(
                            at, arity, 1, integer_index=True) if public_instance else None)
                        if definitions[i] == 'System.Collections.Generic.IList' + chr(96) + '1':
                            ilist_indexer_rows.append((row, generic_integer_indexers[-1]))
                    elif name == 'set_Item':
                        signature = generic_accessor_signature(at, arity, 2, setter=True) if public_instance else None
                        generic_setters.append(signature)
                    elif name[4:] in member_names:
                        signature = generic_accessor_signature(at, arity, 0) if public_instance else None
                        generic_getters.setdefault(name[4:], []).append(signature[0] if signature else None)
                        if definitions[i] == 'System.Linq.IGrouping' + chr(96) + '2' and name == 'get_Key':
                            grouping_key_rows.append((row, signature))

                if (name == 'get_Item' and method_flags & 7 == 6 and
                        method_flags & 0x800 and not method_flags & 0x10):
                    indexers.append(getter_return(at, indexed=True))
                    indexer_signatures.append(method_signature(at))
                elif (name.startswith('get_') and name[4:] in member_names and method_flags & 7 == 6 and
                      method_flags & 0x800 and not method_flags & 0x10):
                    value = getter_return(at, indexed=False)
                    if value:
                        getters[name[4:]] = value
                    else:
                        signature = method_signature(at)
                        if signature and not signature[1] and (signature[0] in (
                                'int', 'long', 'float', 'double', 'decimal', 'bool', 'char') or
                                signature[0].startswith('@external::')):
                            # getter_return's older nominal path recognizes
                            # CLASS only. The exact signature also recognizes
                            # a nonprimitive VALUETYPE result; retain it under
                            # the unique-public-getter/no-name-conflict gate.
                            scalar_getters[name[4:]] = signature[0]
                if name == 'For' and definitions[i] == 'System.Threading.Tasks.Parallel' and name in member_names:
                    parallel_for_methods.append(framework_static_signature(at, row))
                if name in member_names:
                    names.add(name)
                    direct_names.add(name)
                    static_method_conflicts.add(name)
                    signature = (method_signature(at, vector=True) if method_flags & 7 == 6 and
                                 not method_flags & (0x10 | 0x800) else None)
                    overloads.setdefault(name, []).append(signature)
                    if name == 'GetEnumerator':
                        generic_enumerators.append(generic_zero_return(at, arity) if method_flags & 7 == 6 and
                                                   not method_flags & (0x10 | 0x800) else None)
                    # A nonzero argument count can exclude a same-name
                    # instance member only if every declaration is an exact
                    # public instance zero-parameter method.
                    overload_rows.setdefault(name, []).append(row)
                    exact_zero = bool(method_flags & 7 == 6 and not method_flags & (0x10 | 0x800) and
                                      method_signature(at, zero_only=True))
                    if exact_zero:
                        zero_candidates.add(name)
                    if zero_arity.get(name, True):
                        zero_arity[name] = exact_zero
                    # Restrict additional decoding to observed scalar/nominal-result
                    # method families; keep other metadata payloads unchanged.
                    datetime_arithmetic = (definitions[i] == 'System.DateTime' and
                                           name in ('AddDays', 'AddHours', 'AddYears'))
                    if (name in ('ToString', 'AddDays', 'GetCellValue', 'IsNull', 'ImportRow', 'AddTab') or
                            datetime_arithmetic or name == 'PointToClient' and definitions[i] == 'System.Windows.Forms.Control' or
                            name in ('StartsWith', 'EndsWith', 'Contains', 'Substring', 'Replace') and definitions[i] == 'System.String' or
                            name == 'GetType' and definitions[i] == 'System.Object' or
                            name == 'IsInstanceOfType' and definitions[i] == 'System.Type'):
                        scalar = (method_signature(at, allow_void=name in ('ImportRow', 'AddTab')) if method_flags & 7 == 6 and
                                  not method_flags & (0x10 | 0x800) else None)
                        if datetime_arithmetic or name in ('Substring', 'Replace') and definitions[i] == 'System.String':
                            # Complete instance group, including parameter metadata:
                            # a hidden optional/params form must not be excluded by arity.
                            if not scalar or required_instance_formals(row) != len(scalar[1]):
                                scalar = None
                        scalar_overloads.setdefault(name, []).append(scalar)
                elif name.startswith(('get_', 'set_')) and name[4:] in member_names:
                    names.add(name[4:])
            for event_name, entries in events_by_owner.get(i, {}).items():
                names.add(event_name)
                if len(entries) != 1 or event_name in direct_names or event_name in getter_counts:
                    continue
                event, nominal = entries[0]
                accessor_rows = event_accessors.get(event, {})
                if any(len(accessor_rows.get(flag, ())) != 1 for flag in (8, 16)):
                    continue
                valid = True
                for flag, prefix in ((8, 'add_'), (16, 'remove_')):
                    row = accessor_rows[flag][0]
                    if not methods <= row < end_methods:
                        valid = False
                        break
                    at = offsets[6] + (row - 1) * sizes[6]
                    flags = number('H', at + 6)
                    name = string(integer(at + 8, string_size))
                    if (name != prefix + event_name or flags & 7 != 6 or not flags & 0x800 or flags & 0x10 or
                            method_signature(at, allow_void=True) != ('void', ('@external::' + nominal,))):
                        valid = False
                        break
                if valid:
                    event_types[event_name] = nominal
        nominal_properties = {}
        for name, entries in properties_by_owner.get(i, {}).items():
            if (len(entries) != 1 or name in direct_names or name in nested_names.get(i, ()) or
                    name in events_by_owner.get(i, {}) or getter_counts.get(name) != 1):
                continue
            prop, nominal = entries[0]
            accessors = property_accessors.get(prop, {})
            getter_rows = accessors.get(2, ())
            setter_rows = accessors.get(1, ())
            if (kind == 'class' and not arity and set(accessors) == {1, 2} and
                    len(getter_rows) == len(setter_rows) == 1 and
                    all(methods <= row < end_methods for row in (*getter_rows, *setter_rows))):
                # Exact public string setter and its associated getter.
                prop_at = offsets[23] + (prop - 1) * sizes[23]
                blob = integer(prop_at + 2 + string_size, blob_size)
                length, cursor = compressed(blobs + blob, blobs + blobs_size) if blobs and 0 < blob < blobs_size else (0, 0)
                if length == 3 and cursor + length <= blobs + blobs_size and bytes(data[cursor:cursor + length]) == b'\x28\x00\x0e':
                    valid = True
                    for row, prefix, signature in ((getter_rows[0], 'get_', ('string', ())),
                                                   (setter_rows[0], 'set_', ('void', ('string',)))):
                        m = offsets[6] + (row - 1) * sizes[6]
                        flags = number('H', m + 6)
                        if (string(integer(m + 8, string_size)) != prefix + name or
                                flags & 7 != 6 or flags & 0x810 != 0x800 or
                                method_signature(m, allow_void=True) != signature):
                            valid = False
                            break
                    if valid:
                        string_setter_proofs.setdefault(definitions[i], {})[name] = 'string'
            static_nominal = static_property_types.get(prop)
            if (kind == 'struct' and not arity and static_nominal and static_nominal.startswith('@external::') and
                    set(accessors) == {2} and
                    len(getter_rows) == 1 and methods <= getter_rows[0] < end_methods):
                # A struct's static nominal property (e.g. Color.Black)
                # requires the actual property signature and associated
                # unique public static getter, not its accessor spelling alone.
                at = offsets[6] + (getter_rows[0] - 1) * sizes[6]
                method_flags = number('H', at + 6)
                if (string(integer(at + 8, string_size)) == 'get_' + name and
                        method_flags & 7 == 6 and method_flags & 0x810 == 0x810 and
                        method_signature(at, static=True, zero_only=True) == (static_nominal, ())):
                    static_values.setdefault(name, []).append(static_nominal)
            if (not nominal or len(getter_rows) != 1 or any(flag not in (1, 2) for flag in accessors) or
                    len(accessors.get(1, ())) > 1 or not methods <= getter_rows[0] < end_methods):
                continue
            at = offsets[6] + (getter_rows[0] - 1) * sizes[6]
            method_flags = number('H', at + 6)
            if (string(integer(at + 8, string_size)) == 'get_' + name and method_flags & 7 == 6 and
                    method_flags & 0x800 and not method_flags & 0x10 and
                    method_signature(at) == (nominal, ())):
                nominal_properties[name] = nominal
        # New exact scalar/nominal getters require one public instance
        # signature; keep the older string/object/class and indexer contracts.
        getters.update({name: value for name, value in scalar_getters.items()
                        if getter_counts.get(name) == 1 and name not in direct_names})
        getters = {name: value for name, value in getters.items()
                   if not (value.startswith('@external::') and '<' in value) or
                   getter_counts.get(name) == 1 and name not in direct_names}
        bases = ((parent,) if base else ()) + tuple(interfaces.get(i, ()))
        indexer = '' if not indexers else indexers[0] if len(set(indexers)) == 1 else None
        info = (kind, bases, frozenset(names), indexer)
        array_methods = {}
        for name, signatures in overloads.items():
            if (all(signatures) and len({signature[0] for signature in signatures}) == 1 and
                    (definitions[i] != 'System.Type' or name != 'GetProperties' or
                     name not in non_method_names and name not in nested_names.get(i, ()) and
                     name not in events_by_owner.get(i, {}))):
                array_methods[name] = (signatures[0][0], tuple(signature[1] for signature in signatures))
        if (indexer and indexer_signatures and all(signature and signature[0] == indexer and signature[1]
                                                   for signature in indexer_signatures)):
            result[definitions[i]] = info + (getters, array_methods, tuple(signature[1] for signature in indexer_signatures))
        else:
            result[definitions[i]] = (info + (getters, array_methods) if array_methods else
                                      info + (getters,) if getters else info)
        generic_base = generic_ancestry(base)
        generic = generic_interfaces.get(i, ())
        if generic_base or generic:
            # Keep the legacy nominal ancestry unchanged. These separate
            # signatures are used only by proofs that substitute VAR positions.
            entry = result[definitions[i]]
            defaults = ({}, {}, ())
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + ((generic_base, tuple(generic)),)
        positions = {name: slots[0] for name, slots in generic_getters.items()
                     if len(slots) == 1 and slots[0] is not None and name not in direct_names}
        if positions:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()))
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (positions,)
        if len(generic_indexers) == 1 and generic_indexers[0] is not None and 'Item' not in direct_names:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {})
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (generic_indexers[0],)
        if len(generic_setters) == 1 and generic_setters[0] is not None and 'Item' not in direct_names:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None)
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (generic_setters[0],)
        scalar_methods = {name: (signatures[0][0], tuple(signature[1] for signature in signatures))
                          for name, signatures in scalar_overloads.items()
                          if all(signatures) and len({signature[0] for signature in signatures}) == 1 and
                          (name not in ('GetCellValue', 'IsNull', 'ImportRow', 'AddTab', 'Substring', 'Replace', 'PointToClient', 'IsInstanceOfType') or name not in non_method_names) and
                          (name not in ('Substring', 'Replace', 'IsInstanceOfType') or name not in nested_names.get(i, ()) and name not in events_by_owner.get(i, {})) and
                          (signatures[0][0] in ('void', 'string', 'object', 'int', 'long', 'float', 'double', 'decimal', 'bool', 'char') or
                           signatures[0][0].startswith('@external::'))}
        # An ordinary void method with one exact nominal class formal is
        # useful for a contextual Action<T> argument. Only decode singleton
        # groups with this cheap signature prefix; do not expand the general
        # scalar-method inventory or parse unrelated overload families.
        if kind == 'class' and not arity and blobs:
            for name, group in overload_rows.items():
                if (len(group) != 1 or name in scalar_methods or name in non_method_names or
                        name in nested_names.get(i, ()) or name in events_by_owner.get(i, {})):
                    continue
                row = group[0]
                at = offsets[6] + (row - 1) * sizes[6]
                flags = number('H', at + 6)
                value = integer(at + 8 + string_size, blob_size)
                if flags & 7 != 6 or flags & (0x10 | 0x800) or not 0 < value < blobs_size:
                    continue
                length, cursor = compressed(blobs + value, blobs + blobs_size)
                if (length < 5 or cursor + length > blobs + blobs_size or
                        bytes(data[cursor:cursor+4]) != b'\x20\x01\x01\x12'):
                    continue
                signature = method_signature(at, allow_void=True)
                if (signature and signature[0] == 'void' and len(signature[1]) == 1 and
                        signature[1][0].startswith('@external::') and required_instance_formals(row) == 1):
                    scalar_methods[name] = ('void', (signature[1],))
        # The ordinary zero-parameter member wins over a one-parameter
        # member with an omitted optional argument or an expanded params
        # char[]; a required char/char[] overload is simply inapplicable.
        # Require a unique complete known overload group on the CLR String.
        if (string_trim_overloads and None not in string_trim_overloads and
                len(set(string_trim_overloads)) == len(string_trim_overloads) and
                set(string_trim_overloads) in ({(), ('char[]',)}, {(), ('char',), ('char[]',)}) and
                'Trim' not in non_method_names and 'Trim' not in nested_names.get(i, ()) and
                'Trim' not in events_by_owner.get(i, {})):
            scalar_methods['Trim'] = ('string', tuple(string_trim_overloads))
        if scalar_methods:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None)
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (scalar_methods,)
        zero_methods = frozenset(name for name, proven in zero_arity.items() if proven and name not in non_method_names)
        if zero_methods:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {})
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (zero_methods,)
        if len(generic_enumerators) == 1 and generic_enumerators[0] and 'GetEnumerator' not in non_method_names:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset())
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (generic_enumerators[0],)
        if (kind == 'struct' and handler_metadata_complete and i not in handler_blockers and
                not arity and chr(96) not in definitions[i] and type_name(details[i][1]) == 'System.ValueType' and
                not implicit_operator):
            # The special handler marker and conversion operators were
            # scanned independently of requested method names.
            non_handler_structs.add(definitions[i])
        if (kind == 'struct' and definitions[i] in ('System.Int32', 'System.Int64', 'System.Byte', 'System.StringComparison',
                'System.Collections.Immutable.ImmutableArray' + chr(96) + '1') and
                'op_Implicit' in member_names):
            # The complete method list proves operator presence/absence
            # for these exact struct identities, including the competing
            # ImmutableArray selector receiver.
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None)
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (
                implicit_operator, frozenset(nested_names.get(i, ())))
        if kind == 'class' and 'op_Implicit' in member_names:
            # Complete method-list scan, including unrequested operator names.
            # Distinguish absence from older/partial metadata.
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None)
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (
                implicit_operator, frozenset(nested_names.get(i, ())))
            if (len(constructor_signatures) == 1 and constructor_signatures[0] and
                    constructor_signatures[0][0] == 'void' and len(constructor_signatures[0][1]) == 1):
                result[definitions[i]] += (constructor_signatures[0][1][0],)
            if (len(generic_integer_indexers) == 1 and generic_integer_indexers[0] is not None and
                    'Item' not in direct_names):
                entry = result[definitions[i]]
                result[definitions[i]] = entry + ((None,) if len(entry) == 16 else ()) + (generic_integer_indexers[0],)
            if event_types:
                entry = result[definitions[i]]
                result[definitions[i]] = entry + (None, None)[len(entry) - 16:] + (event_types,)
            if (len(delegate_invokes) == 1 and delegate_invokes[0] and delegate_invokes[0][0] == 'void'):
                entry = result[definitions[i]]
                result[definitions[i]] = entry + (None, None, {})[len(entry) - 16:] + (delegate_invokes[0][1],)
        if (subtraction_signatures and all(subtraction_signatures) and not checked_subtraction and
                'op_Implicit' in member_names):
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        implicit_operator, frozenset(nested_names.get(i, ())), None, None, {}, None)
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + ({'op_Subtraction': tuple(subtraction_signatures)},)
        static_nominal_members = {name: values[0] for name, values in static_values.items()
                                  if len(values) == 1 and values[0] and name not in static_method_conflicts
                                  and name not in nested_names.get(i, ()) and name not in event_types}
        if static_nominal_members:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        implicit_operator if 'op_Implicit' in member_names else None,
                        frozenset(nested_names.get(i, ())), None, None, {}, None, {})
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (static_nominal_members,)
        static_results = {}
        if string_implicit_operators == [True]:
            # Every conversion operator on System.String was scanned. A
            # single known span conversion excludes other user-defined
            # string conversions, without treating every non-scalar target
            # or every framework String version as operator-free.
            static_results['op_Implicit(string)'] = '@external::System.ReadOnlySpan' + chr(96) + '1<#char>'
        if (static_nominal_methods == [('@external::System.Guid', ())] and
                'NewGuid' not in non_method_names and 'NewGuid' not in nested_names.get(i, ())):
            static_results['NewGuid'] = '@external::System.Guid'
        # The exact string argument selects the identity overload over the
        # framework span conversion. Do not derive the signature from name
        # presence alone, or from the separate span-returning overload.
        if (sum(signature == ('string', ('string',)) for signature in path_root_signatures) == 1 and
                sum(bool(signature and signature[1] == ('string',)) for signature in path_root_signatures) == 1 and
                'GetPathRoot' not in non_method_names and 'GetPathRoot' not in nested_names.get(i, ())):
            static_results['GetPathRoot(string)'] = 'string'
        if (base64_signatures.count(1) == 1 and all(base64_signatures) and
                'ToBase64String' not in non_method_names and 'ToBase64String' not in nested_names.get(i, ())):
            static_results['ToBase64String(byte[])'] = 'string'
        # A complete ordinary Math overload group can prove a single
        # positional identity conversion without inferring any other
        # numeric conversion or guessing the result from the method name.
        if definitions[i] == 'System.Math' and kind == 'class' and parent == 'System.Object':
            numeric = {'int', 'long', 'float', 'double', 'decimal', 'bool', 'char'}
            for name, signatures in math_static_groups.items():
                if (not all(signatures) or name in non_method_names or name in nested_names.get(i, ()) or
                        name in event_types):
                    continue
                for value, formals in signatures:
                    if (len(formals) == 1 and value in numeric and formals[0] in numeric and
                            sum(other[1] == formals for other in signatures) == 1):
                        static_results[name + '(' + formals[0] + ')'] = value
        if static_results:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        implicit_operator if 'op_Implicit' in member_names else None,
                        frozenset(nested_names.get(i, ())), None, None, {}, None, {}, {}, None)
            # Slot 22 is reserved for the aggregate external extension
            # inventory; the per-type static method proof belongs to slot 23.
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (static_results,)
        if nominal_properties:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        implicit_operator if 'op_Implicit' in member_names else None,
                        frozenset(nested_names.get(i, ())), None, None, {}, None, {}, {}, None, {})
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (nominal_properties,)
        if (len(generic_linq_members) == 1 and generic_linq_members[0][1] is not None and
                (generic_linq_members[0][0] != 'Contains' or
                 'Contains' not in non_method_names and 'Contains' not in nested_names.get(i, ()) and
                 'Contains' not in events_by_owner.get(i, {}))):
            name, proof = generic_linq_members[0]
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        implicit_operator if 'op_Implicit' in member_names else None,
                        frozenset(nested_names.get(i, ())), None, None, {}, None, {}, {}, None, {}, {})
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + ({name: proof},)
        verified_dictionary_projections = {}
        if definitions[i] == 'System.Collections.Generic.Dictionary' + chr(96) + '2':
            verified_dictionary_projections.update(concrete_dictionary_projections(i) or {})
        for name, candidates in dictionary_projections.items():
            if name == 'GetOrAdd':
                forms = [proof for _, proof in candidates]
                if (name not in non_method_names and len(forms) == len(set(forms)) and
                        set(forms) in ({'factory', 'value'}, {'factory', 'value', 'factory_arg'})):
                    verified_dictionary_projections[name] = (0, 1)
                continue
            if len(candidates) != 1 or candidates[0][1] is None:
                continue
            row, proof = candidates[0]
            if name in ('GetEnumerator', 'TryGetValue'):
                if name in non_method_names:
                    continue
            else:
                properties = properties_by_owner.get(i, {}).get(name, ())
                if (name in direct_names or getter_counts.get(name) != 1 or len(properties) != 1 or
                        property_accessors.get(properties[0][0], {}).get(2, ()) != [row]):
                    continue
            verified_dictionary_projections[name] = proof
        if verified_dictionary_projections:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        implicit_operator if 'op_Implicit' in member_names else None,
                        frozenset(nested_names.get(i, ())), None, None, {}, None, {}, {}, None, {}, {}, {}, None)
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (verified_dictionary_projections,)
        legacy_formals = {'@external::System.AppDomain', '@external::System.ActivationContext'}
        if regex_match_overloads:
            expected_matches = {
                (False, ('#string',)), (False, ('#string', '#int')),
                (False, ('#string', '#int', '#int')),
                (True, ('#string', '#string')),
                (True, ('#string', '#string', 'System.Text.RegularExpressions.RegexOptions')),
                (True, ('#string', '#string', 'System.Text.RegularExpressions.RegexOptions', 'System.TimeSpan'))}
            if (kind == 'class' and not arity and parent == 'System.Object' and
                    len(regex_match_overloads) == len(expected_matches) and set(regex_match_overloads) == expected_matches and
                    'Match' not in non_method_names and 'Match' not in nested_names.get(i, ()) and
                    'Match' not in events_by_owner.get(i, {})):
                regex_match_proofs[definitions[i]] = {'MatchString': True}
        if append_format_methods:
            ordinary = {('string', 'object'), ('string', 'object', 'object'),
                        ('string', 'object', 'object', 'object'), ('string', 'object[]')}
            provider = '@external::System.IFormatProvider'
            expected = ordinary | {(provider, *row) for row in ordinary}
            if (kind == 'class' and not arity and parent == 'System.Object' and
                    len(append_format_methods) == len(expected) and set(append_format_methods) == expected and
                    'AppendFormat' not in non_method_names and 'AppendFormat' not in nested_names.get(i, ()) and
                    'AppendFormat' not in events_by_owner.get(i, {})):
                append_format_proofs[definitions[i]] = {'AppendFormat': 'string_object'}
        if (static_callback_methods and all(first for first, _ in static_callback_methods) and
                [exact for first, exact in static_callback_methods if first[0] == 1 and
                 first[1] not in legacy_formals] == [('object', ('@external::System.Type',))] and
                all(first[0] != 1 or first[1] not in legacy_formals or
                    exact and exact[1] == (first[1],) for first, exact in static_callback_methods) and
                'CreateInstance' not in non_method_names and 'CreateInstance' not in nested_names.get(i, ())):
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        implicit_operator if 'op_Implicit' in member_names else None,
                        frozenset(nested_names.get(i, ())), None, None, {}, None, {}, {}, None, {}, {}, {}, None, {})
            proof = {'CreateInstance': '@external::System.Type'}
            # Desktop .NET Framework also exposes remoting/activation
            # overloads. Retain their first formal identities; the binder
            # must prove both Type and object cannot convert to those.
            competing = tuple(sorted({first[1] for first, _ in static_callback_methods
                                      if first[1] in legacy_formals}))
            if competing:
                proof['CreateInstanceOtherFormals'] = competing
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (proof,)
        predicate_group = {'System.Attribute': ('IsDefined','System.Object'),
                           'System.Convert': ('ToInt32','System.Object'),
                           'System.Reflection.PropertyInfo': ('GetValue','System.Reflection.MemberInfo'),
                           'System.Web.HttpUtility': ('UrlEncode','System.Object')}.get(definitions[i])
        if (predicate_group and static_predicate_methods and all(static_predicate_methods) and
                kind == 'class' and not arity and parent == predicate_group[1] and
                predicate_group[0] not in non_method_names and predicate_group[0] not in nested_names.get(i, ())):
            static_predicate_proofs[definitions[i]] = {predicate_group[0]: tuple(static_predicate_methods)}
        if (definitions[i]=='System.Convert' and kind=='class' and not arity and
                flags & 0x180 == 0x180 and parent=='System.Object' and convert_string_methods and
                all(proof and proof[0]==0 and proof[1]=='#string' for proof in convert_string_methods) and
                len({proof[2] for proof in convert_string_methods})==len(convert_string_methods) and
                'ToString' not in non_method_names and 'ToString' not in nested_names.get(i,()) and
                'ToString' not in events_by_owner.get(i,{}) and 'ToString' not in properties_by_owner.get(i,{})):
            static_predicate_proofs.setdefault(definitions[i],{})['ToString']=tuple(convert_string_methods)
        static_sequence_methods = {name: methods[0] for name, methods in (
            ('Cast', static_cast_methods), ('OfType', static_oftype_methods)) if len(methods) == 1 and methods[0] and
            name not in non_method_names and name not in nested_names.get(i, ())}
        if static_sequence_methods:
            entry = result[definitions[i]]
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        implicit_operator if 'op_Implicit' in member_names else None,
                        frozenset(nested_names.get(i, ())), None, None, {}, None, {}, {}, None, {}, {}, {}, None, {}, {}, {})
            result[definitions[i]] = entry + defaults[len(entry) - 4:] + (static_sequence_methods,)
        if parallel_for_methods and 'For' not in non_method_names and 'For' not in nested_names.get(i, ()):
            if all(parallel_for_methods):
                parallel_for_proofs[definitions[i]] = {'For': tuple(parallel_for_methods)}
        if (string_split_overloads and all(string_split_overloads) and any(proof[1] for proof in string_split_overloads) and
                len({proof[0] for proof in string_split_overloads}) == len(string_split_overloads) and
                'Split' not in non_method_names and 'Split' not in nested_names.get(i, ()) and 'Split' not in events_by_owner.get(i, {})):
            string_split_vector_proofs[definitions[i]] = {'SplitCharVector': True}
        if (list_array_methods == [0] and 'ToArray' not in non_method_names and
                'ToArray' not in nested_names.get(i, ()) and 'ToArray' not in events_by_owner.get(i, {})):
            list_array_proofs[definitions[i]] = {'ToArray': 0}
        # Array.ForEach<T>(T[], Action<T>) is static, not an instance
        # candidate for an array extension. Record only the complete exact
        # CLI declaration group, never infer absence from its spelling.
        if (definitions[i] == 'System.Array' and kind == 'class' and not arity and
                parent == 'System.Object' and 'ForEach' in member_names and
                not rows[19] and not rows[22] and 'ForEach' not in non_method_names and
                'ForEach' not in nested_names.get(i, ()) and 'ForEach' not in events_by_owner.get(i, {}) and
                'ForEach' not in properties_by_owner.get(i, {})):
            group = overload_rows.get('ForEach', ())
            if len(group) == 1 and framework_static_signature(
                    offsets[6] + (group[0] - 1) * sizes[6], group[0]) == (
                    1, '#void', ('$0[]', 'System.Action' + chr(96) + '1<$0>')):
                static_array_foreach_proofs[definitions[i]] = {'ForEach': True}
        if (list_action_methods == [0] and 'ForEach' not in non_method_names and
                'ForEach' not in nested_names.get(i, ())):
            list_action_proofs[definitions[i]] = {'ForEach': 0}
        if (encoding_getbytes_methods and None not in encoding_getbytes_methods and
                encoding_getbytes_methods.count('string') == encoding_getbytes_methods.count('char_array') == 1 and
                'GetBytes' not in non_method_names and 'GetBytes' not in nested_names.get(i, ()) and
                'GetBytes' not in events_by_owner.get(i, {})):
            encoding_vector_proofs[definitions[i]] = {'GetBytes': 'string_vector'}
        if (len(image_from_stream_methods) == 3 and None not in image_from_stream_methods and
                set(image_from_stream_methods) == {
                    ('@external::System.Drawing.Image', ('@external::System.IO.Stream',) + ('bool',) * count)
                    for count in range(3)} and 'FromStream' not in non_method_names and
                'FromStream' not in nested_names.get(i, ()) and 'FromStream' not in events_by_owner.get(i, {})):
            image_stream_proofs[definitions[i]] = {'FromStream': 'stream_image'}
        if (definitions[i] == 'System.Collections.Generic.List' + chr(96) + '1' and
                kind == 'class' and arity == 1 and {'GetEnumerator','Current','MoveNext'} <= set(member_names)):
            proof = concrete_dictionary_projections(i, list_single=True)
            if proof:
                nominal_foreach_proofs[definitions[i]] = proof
        if definitions[i] == 'System.Collections.IEnumerator' and kind == 'interface' and 'MoveNext' in member_names:
            group = overload_rows.get('MoveNext', ())
            if (len(group) == 1 and 'MoveNext' not in non_method_names and
                    'MoveNext' not in nested_names.get(i, ()) and 'MoveNext' not in events_by_owner.get(i, {})):
                at = offsets[6] + (group[0] - 1) * sizes[6]
                if number('H',at+6) & 7 == 6 and not number('H',at+6) & (0x10|0x800) and method_signature(at,zero_only=True)==('bool',()):
                    nominal_foreach_proofs[definitions[i]] = {'IteratorMoveNext': True}
        if (kind == 'class' and not arity and len(overload_rows.get('GetEnumerator', ())) == 1 and
                'Current' in member_names and rows[41]):
            # Only a direct TypeDef returning a nested class can qualify.
            row = overload_rows['GetEnumerator'][0]
            at = offsets[6] + (row - 1) * sizes[6]
            value = integer(at + 8 + string_size, blob_size)
            if blobs and 0 < value < blobs_size:
                length, cursor = compressed(blobs + value, blobs + blobs_size)
                end = cursor + length
                if end <= blobs + blobs_size and bytes(data[cursor:cursor+3]) == b'\x20\x00\x12':
                    encoded, cursor = compressed(cursor + 3, end)
                    if cursor == end and encoded & 3 == 0 and 0 < encoded >> 2 < len(details) and details[encoded >> 2][0] & 7 == 2:
                        proof = concrete_dictionary_projections(i, nominal=True)
                        if proof:
                            nominal_foreach_proofs[definitions[i]] = proof
        # A protected required-argument overload cannot satisfy a zero-call.
        # Keep this separate from the legacy public-only zero metadata:
        # on an exact derived CLR class it may precede a public inherited
        # zero overload, including a group containing both on the base.
        if kind == 'class' and not arity:
            for name, group in overload_rows.items():
                if (name in non_method_names or name in nested_names.get(i, ()) or
                        name in events_by_owner.get(i, {})):
                    continue
                visibility = [number('H', offsets[6] + (row - 1) * sizes[6] + 6) & 7 for row in group]
                if 4 not in visibility or any(flags not in (4, 6) for flags in visibility):
                    continue
                counts = [required_instance_formals(row, protected=True) for row in group]
                if (all(count is not None for count in counts) and counts.count(0) <= 1 and
                        all(count > 0 or flags == 6 for count, flags in zip(counts, visibility))):
                    protected_required_proofs.setdefault(definitions[i], {})[name] = tuple(sorted(counts))
        # Complete required instance groups for the exact nominal Rectangle
        # invocation vector. No name-only or arity-only receiver inference.
        rectangle = '@external::System.Drawing.Rectangle'
        rectangle_vector = (rectangle, 'int', 'bool', 'bool', 'bool', rectangle, 'bool', 'bool')
        if kind == 'class' and not arity:
            for name in ('RectangleToScreen', 'PointToScreen', 'Show'):
                group = overload_rows.get(name, ())
                if (not group or name in non_method_names or name in nested_names.get(i, ()) or
                        name in events_by_owner.get(i, {}) or
                        name in ('RectangleToScreen', 'PointToScreen') and definitions[i] != 'System.Windows.Forms.Control'):
                    continue
                signatures = [method_signature(offsets[6] + (row - 1) * sizes[6], allow_void=True)
                              for row in group]
                if not all(signatures):
                    continue
                if name == 'RectangleToScreen' and signatures != [(rectangle, (rectangle,))]:
                    continue
                point = '@external::System.Drawing.Point'
                if name == 'PointToScreen' and signatures != [(point, (point,))]:
                    continue
                if name == 'Show' and signatures.count(('void', rectangle_vector)) != 1:
                    continue
                # Decode parameter/attribute tables only for the few exact
                # nominal vector families, not unrelated UI Show methods.
                if any(required_instance_formals(row) != len(signature[1]) for row, signature in zip(group, signatures)):
                    continue
                nominal_rectangle_call_proofs.setdefault(definitions[i], {})[name] = tuple(signatures)
        for name in zero_candidates - non_method_names - nested_names.get(i, set()):
            group = overload_rows[name]
            if len(group) < 2:
                continue
            counts = [required_instance_formals(row) for row in group]
            if counts.count(0) == 1 and all(count is not None for count in counts):
                zero_overload_proofs.setdefault(definitions[i], {})[name] = tuple(sorted(counts))
        if ilist_indexer_rows and kind == 'interface' and arity == 1:
            properties = properties_by_owner.get(i, {}).get('Item', ())
            if (len(ilist_indexer_rows) == 1 and ilist_indexer_rows[0][1] == 0 and
                    len(properties) == 1 and 'Item' not in direct_names and
                    'Item' not in nested_names.get(i, ()) and 'Item' not in events_by_owner.get(i, {})):
                prop = properties[0][0]
                accessors = property_accessors.get(prop, {})
                if (set(accessors) <= {1, 2} and accessors.get(2) == [ilist_indexer_rows[0][0]] and
                        len(accessors.get(1, ())) <= 1):
                    at = offsets[23] + (prop - 1) * sizes[23]
                    blob = integer(at + 2 + string_size, blob_size)
                    length, cursor = compressed(blobs + blob, blobs + blobs_size) if blobs and 0 < blob < blobs_size else (0, 0)
                    if (length == 5 and cursor + length <= blobs + blobs_size and
                            bytes(data[cursor:cursor + length]) == b'\x28\x01\x13\x00\x08'):
                        entry = result[definitions[i]]
                        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                                    None, frozenset(), None)
                        result[definitions[i]] = entry + defaults[len(entry) - 4:] + (0,)
        if grouping_key_rows and kind == 'interface':
            properties = properties_by_owner.get(i, {}).get('Key', ())
            if (len(grouping_key_rows) == 1 and grouping_key_rows[0][1] == (0,) and
                    len(properties) == 1 and getter_counts.get('Key') == 1 and 'Key' not in direct_names and
                    'Key' not in nested_names.get(i, ()) and 'Key' not in events_by_owner.get(i, {}) and
                    property_accessors.get(properties[0][0]) == {2: [grouping_key_rows[0][0]]}):
                # Verify the property signature also returns the first VAR.
                prop = offsets[23] + (properties[0][0] - 1) * sizes[23]
                blob = integer(prop + 2 + string_size, blob_size)
                length, cursor = compressed(blobs + blob, blobs + blobs_size) if blobs and 0 < blob < blobs_size else (0, 0)
                if length == 4 and cursor + length <= blobs + blobs_size and bytes(data[cursor:cursor + length]) == b'\x28\x00\x13\x00':
                    anonymous_pipeline_signatures[definitions[i]] = {'Key': 0}
    # Exact signatures of known CLI extension declarations are independent
    # of name-filtered instance metadata. Keep multiplicity and omit entire
    # operation proof for an unsupported overload; the aggregate inventory
    # still contains its owner so the binder cannot infer its absence.
    for definition, methods in datarow_signatures.items():
        entry = result.get(definition)
        if not entry or entry[0] != 'class':
            continue
        verified = {name: tuple(signatures) for name, signatures in methods.items() if all(
            signatures)}
        if verified:
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {},
                        None, {}, {}, {}, {})
            result[definition] = entry + defaults[len(entry) - 4:] + (verified,)
    for declaring, operations in grouped_signatures.items():
        entry = result.get(declaring)
        if not entry or entry[0] != 'class':
            continue
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None, None,
                    frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        proof = {name: tuple(signatures) for name, signatures in operations.items()}
        result[declaring] = padded[:32] + (proof,) + padded[33:]
    # Slot 33 is independent of the legacy all-zero overload inventory.
    # Preserve the preceding slots even when this class has LINQ proofs.
    for declaring, proofs in zero_overload_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None, None,
                    frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        result[declaring] = padded[:33] + (proofs,) + padded[34:]
    for declaring, operations in anonymous_pipeline_signatures.items():
        entry = result.get(declaring)
        if not entry:
            continue
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None, None,
                    frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        proof = {name: (value if name == 'Key' else tuple(value)) for name, value in operations.items()}
        result[declaring] = padded[:34] + (proof,) + padded[35:]
    for declaring, proof in string_setter_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None, None,
                    frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        result[declaring] = padded[:35] + (proof,) + padded[36:]
    for declaring, proof in append_format_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None, None,
                    frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        result[declaring] = padded[:36] + (proof,) + padded[37:]
    for declaring, proof in static_predicate_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        result[declaring] = padded[:37] + (proof,) + padded[38:]
    # Exact closed interfaces supplement Cast and concrete Where proofs. Keep the
    # existing generic VAR ancestry and every other consumer unchanged.
    for owner, concrete in concrete_interfaces.items():
        declaring = definitions[owner] if 0 < owner < len(definitions) else None
        if declaring not in result:
            continue
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        result[declaring] = padded[:38] + ({'ConcreteInterfaces': tuple(concrete)},) + padded[39:]
    for declaring, proof in list_action_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        result[declaring] = padded[:39] + (proof,) + padded[40:]
    for declaring, proof in encoding_vector_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        result[declaring] = padded[:40] + (proof,) + padded[41:]
    # Slot 41 is reserved for a complete protected-required instance
    # overload group; slot 40 remains independently available.
    for declaring, proof in protected_required_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        padded += ({},) * max(0, 42 - len(padded))
        result[declaring] = padded[:41] + (proof,) + padded[42:]
    for declaring, proof in attribute_extension_signatures.items():
        if declaring not in result:
            continue
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        padded += ({},) * max(0, 43 - len(padded))
        result[declaring] = padded[:42] + ({name: tuple(shapes) for name, shapes in proof.items()},) + padded[43:]
    # Slot 42 is reserved for the independent reflection proof.
    for declaring, proof in image_stream_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        padded += ({},) * max(0, 44 - len(padded))
        result[declaring] = padded[:43] + (proof,) + padded[44:]
    # Slot 44 is independent of all existing signature proofs. Do not
    # replace earlier metadata slots, including separately reserved 40–43.
    if handler_metadata_complete:
        for declaring in non_handler_structs:
            entry = result.get(declaring)
            if not entry or entry[0] != 'struct':
                continue
            defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                        None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                        {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
            padded = entry + defaults[len(entry) - 4:]
            padded += ({},) * max(0,44-len(padded))
            result[declaring] = padded[:44] + ({'NonHandlerStruct': True},) + padded[45:]
    for declaring, proof in parallel_for_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        padded += ({},) * max(0, 46 - len(padded))
        result[declaring] = padded[:45] + (proof,) + padded[46:]
    for declaring, proof in string_split_vector_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        padded += ({},) * max(0, 48 - len(padded))
        result[declaring] = padded[:47] + (proof,) + padded[48:]
    for declaring, proof in nominal_rectangle_call_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        padded += ({},) * max(0, 49 - len(padded))
        result[declaring] = padded[:48] + (proof,) + padded[49:]
    for declaring, proof in list_array_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        padded += ({},) * max(0, 50 - len(padded))
        result[declaring] = padded[:49] + (proof,) + padded[50:]
    for declaring, proof in regex_match_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:47]
        padded += ({},) * max(0, 51 - len(padded))
        result[declaring] = padded[:50] + (proof,) + padded[51:]
    # Slot 52: exact static-only Array.ForEach declaration. Preserve the
    # independent slots 49–51 and their empty placeholders.
    for declaring, proof in static_array_foreach_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        padded += ({},) * max(0, 53 - len(padded))
        result[declaring] = padded[:52] + (proof,) + padded[53:]
    for declaring, proof in nominal_foreach_proofs.items():
        entry = result[declaring]
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None,
                    None, frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None,
                    {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
        padded = entry + defaults[len(entry) - 4:]
        padded += ({},) * max(0, 52 - len(padded))
        result[declaring] = padded[:51] + (proof,) + padded[52:]
    return result


def reference_types(items, project, member_names=(), metadata_cache=None):
    """Return only unambiguous globally visible reference types and their hashes."""
    types, hashes, seen = {}, {}, set()
    extension_methods = ExtensionInventory() if member_names else None
    for item in items:
        aliases = item.get('Aliases', '')
        if aliases and 'global' not in (a.strip() for a in aliases.split(',')):
            continue
        path = Path(item.get('FullPath') or item['Identity'])
        path = (Path(project).parent / path).resolve()
        if path in seen:
            continue
        seen.add(path)
        if not path.is_file():
            return {}, {}
        try:
            with path.open('rb') as stream:
                if not path.stat().st_size:
                    return {}, {}
                with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    if pe_info(data)['format'] != 'managed_pe':
                        return {}, {}
                    if metadata_cache is None:
                        inventory = ExtensionInventory() if extension_methods is not None else None
                        found = assembly_types(data, member_names, inventory)
                        if extension_methods is not None:
                            extension_methods.merge(inventory)
                        hashes[str(path)] = hashlib.sha256(data).hexdigest()
                    else:
                        digest = hashlib.sha256(data).hexdigest()
                        cached = metadata_cache.get(digest, member_names)
                        if cached is not None:
                            found, inventory = cached
                            if hashlib.sha256(data).hexdigest() != digest:
                                return {}, {}
                        else:
                            inventory = ExtensionInventory() if extension_methods is not None else None
                            found = assembly_types(data, member_names, inventory)
                            # Do not publish decoded metadata under a hash
                            # if an input changed while it was being read.
                            if hashlib.sha256(data).hexdigest() != digest:
                                return {}, {}
                            metadata_cache.put(digest, member_names, found, inventory)
                        if extension_methods is not None:
                            extension_methods.merge(inventory)
                        hashes[str(path)] = digest
        except (OSError, ValueError, UnicodeError, struct.error, OverflowError):
            return {}, {}
        for name, info in found.items():
            types[name] = info if name not in types else None
    if extension_methods is not None and (obj := types.get('System.Object')):
        defaults = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None, None,
                    frozenset(), None, None, {}, None, {}, {}, None, {}, {}, {}, None)
        padded = obj + defaults[len(obj) - 4:]
        inventory = None if None in extension_methods else frozenset(extension_methods)
        # Preserve the legacy global name inventory (22), and add the
        # separate namespace proof (26) without changing later slots.
        type_row = padded[:22] + (inventory,) + padded[23:26] + (
            extension_methods.namespace_map(),) + padded[27:]
        # Preserve candidate multiplicity; unknown signatures and unusual
        # owners are deliberately carried as blockers rather than dropped.
        type_row += ({},) * max(0, 29 - len(type_row))
        shapes = {name: tuple(owners) for name, owners in extension_methods.exact_shapes.items()}
        types['System.Object'] = type_row[:29] + (shapes,) + type_row[30:]
    return {name: info for name, info in types.items() if info}, hashes
