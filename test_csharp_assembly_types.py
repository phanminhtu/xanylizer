"""CLI metadata and reference freshness tests without a .NET runtime."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest

from csharp_assembly_types import assembly_types, reference_types
from csharp_receiver_binding import ReceiverBindings


def managed_fixture(generic=False, generic_getters=False, nested_ancestry=False, generic_indexer=False, generic_setter=False, numeric_getters=False, scalar_methods=False, zero_methods=False, generic_enumerator=False, implicit_operator=False, nested_table=False, callback_ctor=False, static_nominal=False, static_callback=False):
    strings = bytearray(b'\0')

    def string(value):
        offset = len(strings)
        strings.extend(value.encode() + b'\0')
        return offset

    system, example = string('System'), string('Example')
    obj, value_type = string('Object'), string('Type' if static_callback else 'ValueType')
    module, base, derived, interface, point = map(string, ('<Module>', 'Base', 'Derived', 'IWork', 'Point'))
    reserved, get_item, get_value, get_child = map(string, ('Reserved', 'get_Item', 'get_Value', 'get_Child'))
    find, mixed, static = map(string, ('Find', 'Mixed', 'op_Implicit' if implicit_operator else 'Static'))
    valid = (1 << 1) | (1 << 2) | (1 << 6) | (1 << 9)
    if static_callback:
        static_nominal = True
        base = string('Activator')
    if static_nominal:
        assert not generic and not nested_table
        valid |= 1 << 4
    if nested_table:
        valid |= 1 << 41
    if generic:
        valid |= 1 << 27
        collection, enumerable, generic_type, closed_type = map(
            string, ('Collection'+chr(96)+'1', 'IEnumerable'+chr(96)+'1', 'Generic'+chr(96)+'2', 'Closed'))
        getters = ([
            (0x806, 'get_Key', b'\x20\x00\x13\x00'),
            (0x806, 'get_Value', b'\x20\x00\x13\x01'),
            (0x806, 'get_OutOfRange', b'\x20\x00\x13\x02'),
            (0x806, 'get_MethodVar', b'\x20\x00\x1e\x00'),
            (0x816, 'get_StaticVar', b'\x20\x00\x13\x00'),
            (0x801, 'get_Private', b'\x20\x00\x13\x00'),
            (0x806, 'get_Indexed', b'\x20\x01\x13\x00\x08'),
            (0x806, 'get_Trailing', b'\x20\x00\x13\x00\x08'),
            (0x806, 'get_Ambiguous', b'\x20\x00\x13\x00'),
            (0x806, 'get_Ambiguous', b'\x20\x00\x13\x01'),
            (0x806, 'get_Conflict', b'\x20\x00\x13\x00'),
            (6, 'Conflict', b'\x20\x00\x13\x01'),
        ] if generic_getters else [])
        if generic_indexer:
            signature = b'\x20\x01\x13\x01\x13\x00'
            if generic_indexer == 'integer':
                signature = b'\x20\x01\x13\x01\x08'
            elif generic_indexer == 'integer_trailing':
                signature = b'\x20\x01\x13\x01\x08\x08'
            elif generic_indexer == 'integer_static':
                signature = b'\x20\x01\x13\x01\x08'
            elif generic_indexer == 'integer_ambiguous':
                signature = b'\x20\x01\x13\x01\x08'
            elif generic_indexer == 'mvar':
                signature = signature[:-2] + b'\x1e\x00'
            if generic_indexer == 'trailing':
                signature += b'\x08'
            getters.append((0x816 if generic_indexer in ('static', 'integer_static') else 0x806, 'get_Item', signature))
            if generic_indexer in ('ambiguous', 'integer_ambiguous'):
                getters.append((0x806, 'get_Item', b'\x20\x01\x13\x00\x13\x01'))
        if generic_setter:
            signature = b'\x20\x02\x01\x13\x00\x13\x01'
            if generic_setter == 'mvar':
                signature = signature[:-2] + b'\x1e\x01'
            elif generic_setter == 'nonvoid':
                signature = b'\x20\x02\x08\x13\x00\x13\x01'
            elif generic_setter == 'trailing':
                signature += b'\x08'
            getters.append((0x816 if generic_setter == 'static' else 0x806, 'set_Item', signature))
            if generic_setter == 'ambiguous':
                getters.append((0x806, 'set_Item', b'\x20\x02\x01\x13\x01\x13\x00'))
        if numeric_getters:
            decimal_ref = ((5 + bool(nested_ancestry)) << 2) | 1
            getters.extend([
                (0x806, 'get_IntValue', b'\x20\x00\x08'),
                (0x806, 'get_LongValue', b'\x20\x00\x0a'),
                (0x806, 'get_FloatValue', b'\x20\x00\x0c'),
                (0x806, 'get_DoubleValue', b'\x20\x00\x0d'),
                (0x806, 'get_DecimalValue', bytes((0x20, 0x00, 0x11, decimal_ref))),
                (0x806, 'get_BoolValue', b'\x20\x00\x02'),
                (0x806, 'get_CharValue', b'\x20\x00\x03'),
                (0x806, 'get_ByteValue', b'\x20\x00\x05'),
                (0x816, 'get_StaticValue', b'\x20\x00\x08'),
                (0x801, 'get_PrivateValue', b'\x20\x00\x08'),
                (0x806, 'get_IndexedValue', b'\x20\x01\x08\x08'),
                (0x806, 'get_TrailingValue', b'\x20\x00\x08\x08'),
                (0x806, 'get_AmbiguousValue', b'\x20\x00\x08'),
                (0x806, 'get_AmbiguousValue', b'\x20\x00\x0a'),
                (0x806, 'get_ConflictValue', b'\x20\x00\x08'),
                (6, 'ConflictValue', b'\x20\x00\x08'),
                (0x806, 'get_StructValue', b'\x20\x00\x11\x14'),
                (0x816, 'get_StaticStruct', b'\x20\x00\x11\x14'),
                (0x801, 'get_PrivateStruct', b'\x20\x00\x11\x14'),
                (0x806, 'get_TrailingStruct', b'\x20\x00\x11\x14\x08'),
                (0x806, 'get_IndexedStruct', b'\x20\x01\x11\x14\x08'),
                (0x806, 'get_AmbiguousStruct', b'\x20\x00\x11\x14'),
                (0x806, 'get_AmbiguousStruct', b'\x20\x00\x11\x14'),
                (0x806, 'get_ConflictStruct', b'\x20\x00\x11\x14'),
                (6, 'ConflictStruct', b'\x20\x00\x11\x14'),
            ])
        if scalar_methods:
            getters.extend([
                (6, 'AddDays', b'\x20\x01\x12\x08\x0d'),
                (6, 'ToString', b'\x20\x00\x0e'),
                (6, 'ToString', b'\x20\x01\x0e\x0e'),
                (6, 'ToString', b'\x20\x01\x0e\x12\x05'),
            ])
            variants = {
                'static': (0x16, b'\x00\x01\x0e\x08'),
                'private': (1, b'\x20\x01\x0e\x08'),
                'mixed': (6, b'\x20\x01\x08\x08'),
                'trailing': (6, b'\x20\x01\x0e\x08\x08'),
                'unknown': (6, b'\x20\x01\x0e\x10\x08'),
            }
            if scalar_methods in variants:
                flags, data = variants[scalar_methods]
                getters.append((flags, 'ToString', data))
        if generic_enumerator:
            # TypeRef #4 is Example.IEnumerable<T>; its nominal identity
            # is intentionally checked separately by the consuming binder.
            signature = b'\x20\x00\x15\x12\x11\x01\x13\x01'
            if generic_enumerator == 'mvar':
                signature = signature[:-2] + b'\x1e\x01'
            elif generic_enumerator == 'trailing':
                signature += b'\x08'
            elif generic_enumerator == 'range':
                signature = signature[:-1] + b'\x02'
            elif generic_enumerator == 'parameter':
                signature = b'\x20\x01' + signature[2:] + b'\x08'
            getters.append((0x16 if generic_enumerator == 'static' else 1 if generic_enumerator == 'private' else 6,
                            'GetEnumerator', signature))
            if generic_enumerator == 'ambiguous':
                getters.append((6, 'GetEnumerator', signature))
            if generic_enumerator == 'property':
                getters.append((0x806, 'get_GetEnumerator', b'\x20\x00\x13\x00'))
        if callback_ctor:
            data = b'\x20\x01\x01\x0e'
            if callback_ctor == 'trailing':
                data += b'\x08'
            elif callback_ctor == 'nonvoid':
                data = b'\x20\x01\x08\x0e'
            flags = 0x1801 if callback_ctor == 'private' else 0x1816 if callback_ctor == 'static' else 0x1806
            getters.append((flags, '.ctor', data))
            if callback_ctor == 'ambiguous':
                getters.append((0x1806, '.ctor', b'\x20\x01\x01\x1c'))
        if zero_methods:
            getters.extend([
                (6, 'Zero', b'\x20\x00\x01'),
                (6, 'NominalZero', b'\x20\x00\x12\x05'),
                (6, 'MixedZero', b'\x20\x00\x01'),
                (6, 'MixedZero', b'\x20\x01\x01\x08'),
                (0x16, 'StaticZero', b'\x00\x00\x01'),
                (1, 'PrivateZero', b'\x20\x00\x01'),
                (6, 'TrailingZero', b'\x20\x00\x01\x08'),
                (6, 'PropertyCollision', b'\x20\x00\x01'),
                (0x806, 'get_PropertyCollision', b'\x20\x00\x08'),
            ])
        tables = bytearray(struct.pack('<IBBBBQQIIIII', 0, 2, 0, 0, 1, valid, 0,
                                       4 + bool(nested_ancestry) + bool(numeric_getters), 8 + bool(nested_table), 9 + len(getters), 2, 3))
    elif static_nominal:
        tables = bytearray(struct.pack('<IBBBBQQIIIII', 0, 2, 0, 0, 1, valid, 0, 4 if static_callback == 'framework' else 2, 6, 3, 12, 1))
    else:
        tables = bytearray(struct.pack('<IBBBBQQIIII', 0, 2, 0, 0, 1, valid, 0, 2, 6 + bool(nested_table), 9, 1))
    if nested_table:
        tables.extend(struct.pack('<I',1))
    tables.extend(struct.pack('<HHH', 0, obj, system))
    tables.extend(struct.pack('<HHH', 0, value_type, system))
    if static_callback == 'framework':
        tables.extend(struct.pack('<HHH', 0, string('ActivationContext'), system))
        tables.extend(struct.pack('<HHH', 0, string('AppDomain'), system))
    if generic:
        tables.extend(struct.pack('<HHH', 0, collection, example))
        tables.extend(struct.pack('<HHH', 0, enumerable, example))
        if nested_ancestry:
            tables.extend(struct.pack('<HHH', 0, string('Pair' + chr(96) + '2'), example))
        if numeric_getters:
            tables.extend(struct.pack('<HHH', 0, string('Decimal'), system))
    for flags, name, namespace, parent, method in (
            (0, module, 0, 0, 1), (1, base, system if static_callback else example, 5, 1), (1, derived, example, 8, 10),
            (0x21, interface, example, 0, 10), (1, point, example, 9, 10), (1, obj, system, 0, 10)):
        tables.extend(struct.pack('<IHHHHH', flags, name, namespace, parent, 4 if static_nominal and method == 10 else 1,
                                  method + (3 if static_nominal and method == 10 else 0)))
    if generic:
        tables.extend(struct.pack('<IHHHHH', 1, generic_type, example, 6, 1, 10))
        tables.extend(struct.pack('<IHHHHH', 1, closed_type, example, 14, 1, 10 + len(getters)))
    if nested_table:
        tables.extend(struct.pack('<IHHHHH', 3, string('Hidden'), 0, 5, 1, 10 + (len(getters) if generic else 0)))
    if static_nominal:
        # Blob at offset 15 (length 3; FIELD, CLASS Base).
        for flags, name in ((0x16, 'Field'), (0x06, 'InstanceField'), (0x11, 'PrivateField')):
            tables.extend(struct.pack('<HHH', flags, string(name), 15))
    tables.extend(struct.pack('<IHHHHH', 0, 0, 6, reserved, 0, 1))
    tables.extend(struct.pack('<IHHHHH', 0, 0, 0x806, get_item, 1, 1))
    tables.extend(struct.pack('<IHHHHH', 0, 0, 0x806, get_value, 6, 1))
    tables.extend(struct.pack('<IHHHHH', 0, 0, 0x806, get_child, 10, 1))
    blob = bytearray(b'\0\x04\x20\x01\x1c\x08\x03\x20\x00\x0e\x04\x20\x00\x12\x08')
    def signature(data):
        offset = len(blob)
        blob.extend(bytes([len(data)]) + data)
        return offset
    if static_nominal:
        assert signature(b'\x06\x12\x08') == 15
    no_args = signature(b'\x20\x00\x1d\x12\x08')
    with_string = signature(b'\x20\x01\x1d\x12\x08\x0e')
    object_result = signature(b'\x20\x01\x1c\x0e')
    for flags, name, sig in ((6, find, no_args), (6, find, with_string), (6, mixed, no_args),
                              (6, mixed, object_result), (0x16, static, no_args)):
        tables.extend(struct.pack('<IHHHHH', 0, 0, flags, name, sig, 1))
    if static_callback:
        one = b'\x00\x01\x1c\x12\x09'
        other = b'\x00\x02\x1c\x12\x09\x1d\x1c'
        if static_callback == 'object':
            other = b'\x00\x02\x1c\x1c\x1d\x1c'
        elif static_callback == 'duplicate':
            other = one
        elif static_callback == 'generic':
            other = b'\x10\x01\x01\x1e\x00\x1e\x00'
        additional = b'\x10\x01\x00\x1e\x00'
        if static_callback == 'framework':
            other = b'\x00\x01\x1c\x12\x0d'  # ActivationContext one-arg
            additional = b'\x00\x02\x1c\x12\x11\x0e'  # AppDomain first
        for flags, data in ((1 if static_callback == 'private' else 0x16, one),
                            (0x16, other), (0x16, additional)):
            tables.extend(struct.pack('<IHHHHH', 0, 0, flags, string('CreateInstance'), signature(data), 1))
    elif static_nominal:
        for flags, name, data in ((0x816, 'get_Choice', b'\x00\x00\x12\x08'),
                                  (0x806, 'get_InstanceChoice', b'\x20\x00\x12\x08'),
                                  (0x811, 'get_PrivateChoice', b'\x00\x00\x12\x08')):
            tables.extend(struct.pack('<IHHHHH', 0, 0, flags, string(name), signature(data), 1))
    if generic:
        for flags, name, data in getters:
            tables.extend(struct.pack('<IHHHHH', 0, 0, flags, string(name), signature(data), 1))
    tables.extend(struct.pack('<HH', 3, 16))
    if generic:
        tables.extend(struct.pack('<HH', 7, 10))
        base_sig = signature(b'\x15\x12\x0d\x01\x13\x01')
        iface_data = b'\x15\x12\x11\x01\x13\x00'
        if nested_ancestry:
            iface_data = b'\x15\x12\x11\x01\x15\x11\x15\x02\x13\x00\x13\x01'
            if nested_ancestry == 'mvar':
                iface_data = iface_data[:-2] + b'\x1e\x01'
        iface_sig = signature(iface_data)
        closed_sig = signature(b'\x15\x12\x0d\x01\x08')
        tables.extend(struct.pack('<HHH', base_sig, iface_sig, closed_sig))
    if nested_table:
        tables.extend(struct.pack('<HH',9 if generic else 7,2))
    version = b'v4.0.30319\0\0'
    header = bytearray(b'BSJB' + struct.pack('<HHII', 1, 1, 0, len(version)) + version)
    header.extend(struct.pack('<HH', 0, 3))
    stream_header_size = 12 + 20 + 16
    start = len(header) + stream_header_size
    header.extend(struct.pack('<II', start, len(tables)) + b'#~\0\0')
    header.extend(struct.pack('<II', start + len(tables), len(strings)) + b'#Strings\0\0\0\0')
    header.extend(struct.pack('<II', start + len(tables) + len(strings), len(blob)) + b'#Blob\0\0\0')
    metadata = header + tables + strings + blob
    data = bytearray(0x400 + len(metadata))
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 0x3c, 0x80)
    data[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<HH', data, 0x84, 0x14c, 1)
    struct.pack_into('<H', data, 0x94, 224)
    struct.pack_into('<H', data, 0x98, 0x10b)
    struct.pack_into('<I', data, 0x98 + 92, 16)
    struct.pack_into('<II', data, 0x98 + 96 + 14 * 8, 0x2000, 72)
    struct.pack_into('<IIII', data, 0x98 + 224 + 8, len(data) - 0x200, 0x2000, len(data) - 0x200, 0x200)
    struct.pack_into('<II', data, 0x208, 0x2200, len(metadata))
    data[0x400:] = metadata
    return data



def zero_overload_fixture(mode='exact'):
    """Minimal CLI with complete MethodDef/Param rows for an overload group."""
    strings, blob = bytearray(b'\0'), bytearray(b'\0')
    def string(value):
        offset = len(strings)
        strings.extend(value.encode() + b'\0')
        return offset
    def signature(value):
        offset = len(blob)
        blob.extend(bytes([len(value)]) + value)
        return offset
    sig0 = signature(b'\x20\x00\x08')
    sig1 = signature({'static': b'\x00\x01\x08\x08', 'params': b'\x20\x01\x08\x1d\x08',
                      'unknown': b'\x20\x01\x08\x13\x00', 'duplicate': b'\x20\x00\x08'}.get(
                          mode, b'\x20\x01\x08\x08'))
    method, module, base, obj, example, system = map(
        string, ('Open', '<Module>', 'Dialog', 'Object', 'Example', 'System'))
    params = 0 if mode in ('missing', 'duplicate') else 1
    valid = (1 << 2) | (1 << 6) | (1 << 8)
    if mode == 'attributed':
        valid |= 1 << 12
    counts = [3, 2, params] + ([1] if mode == 'attributed' else [])
    tables = bytearray(struct.pack('<IBBBBQQ', 0, 2, 0, 0, 1, valid, 0))
    tables.extend(struct.pack('<' + 'I' * len(counts), *counts))
    for flags, name, ns, parent, start in (
            (0, module, 0, 0, 1), (1, base, example, 12, 1), (1, obj, system, 0, 3)):
        tables.extend(struct.pack('<IHHHHH', flags, name, ns, parent, 1, start))
    tables.extend(struct.pack('<IHHHHH', 0, 0, 6, method, sig0, 1))
    tables.extend(struct.pack('<IHHHHH', 0, 0, 0x16 if mode == 'static' else 1 if mode == 'private' else 4 if mode == 'protected' else 6,
                              method, sig1, 1))
    if params:
        flags = 0x10 if mode == 'optional' else 0x1000 if mode == 'default' else 0
        tables.extend(struct.pack('<HHH', flags, 1, string('arg')))
    if mode == 'attributed':
        # A CustomAttribute parent of Param1; constructor identity irrelevant
        # because any attributed formal is rejected by this narrow proof.
        tables.extend(struct.pack('<HHH', (1 << 5) | 4, 0, 0))
    version = b'v4.0.30319\0\0'
    header = bytearray(b'BSJB' + struct.pack('<HHII', 1, 1, 0, len(version)) + version)
    header.extend(struct.pack('<HH', 0, 3))
    start = len(header) + 12 + 20 + 16
    header.extend(struct.pack('<II', start, len(tables)) + b'#~\0\0')
    header.extend(struct.pack('<II', start + len(tables), len(strings)) + b'#Strings\0\0\0\0')
    header.extend(struct.pack('<II', start + len(tables) + len(strings), len(blob)) + b'#Blob\0\0\0')
    metadata = header + tables + strings + blob
    data = bytearray(0x400 + len(metadata))
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 0x3c, 0x80)
    data[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<HH', data, 0x84, 0x14c, 1)
    struct.pack_into('<H', data, 0x94, 224)
    struct.pack_into('<H', data, 0x98, 0x10b)
    struct.pack_into('<I', data, 0x98 + 92, 16)
    struct.pack_into('<II', data, 0x98 + 96 + 14 * 8, 0x2000, 72)
    struct.pack_into('<IIII', data, 0x98 + 224 + 8, len(data) - 0x200, 0x2000, len(data) - 0x200, 0x200)
    struct.pack_into('<II', data, 0x208, 0x2200, len(metadata))
    data[0x400:] = metadata
    return data


def extension_namespace_fixture(nested=False, marker=False, unknown_namespace=False):
    """Minimal CLI tables with method extension attributes and exact owners."""
    strings = bytearray(b'\0')
    def string(value):
        if not value:
            return 0
        index = len(strings)
        strings.extend(value.encode() + b'\0')
        return index

    methods = [('Outside' if unknown_namespace else 'Library.First', 'Extensions', 0x181, 'Render'),
               ('Library.Second', 'Extensions', 0x180, 'Render'),
               ('', 'Extensions', 0x181, 'GlobalOnly')]
    if nested:
        methods.append(('', 'Nested', 0x183, 'NestedOnly'))
    refs = [('System.Runtime.CompilerServices', 'ExtensionAttribute')]
    if marker:
        refs.append(('System.Runtime.CompilerServices', 'ExtensionMarkerAttribute'))
    valid = sum(1 << index for index in (1, 2, 6, 10, 12)) | ((1 << 41) if nested else 0)
    counts = [len(refs), len(methods) + 2, len(methods), 1, len(methods)]
    if nested:
        counts.append(1)
    tables = bytearray(struct.pack('<IBBBBQQ', 0, 2, 0, 0, 1, valid, 0))
    tables.extend(struct.pack('<' + 'I' * len(counts), *counts))
    for namespace, name in refs:
        tables.extend(struct.pack('<HHH', 0, string(name), string(namespace)))
    for namespace, name, flags in [('', '<Module>', 0), ('System', 'Object', 1)]:
        tables.extend(struct.pack('<IHHHHH', flags, string(name), string(namespace), 0, 1, 1))
    for row, (namespace, name, flags, _) in enumerate(methods, 1):
        if unknown_namespace and row == 1:
            namespace = 'Broken+Namespace'
        tables.extend(struct.pack('<IHHHHH', flags, string(name), string(namespace), 0, 1, row))
    for _, _, _, name in methods:
        tables.extend(struct.pack('<IHHHHH', 0, 0, 0x16, string(name), 0, 1))
    tables.extend(struct.pack('<HHH', 9, string('.ctor'), 0)) # TypeRef ExtensionAttribute
    for row in range(1, len(methods) + 1):
        tables.extend(struct.pack('<HHH', row << 5, 11, 0))  # MethodDef, MemberRef
    if nested:
        tables.extend(struct.pack('<HH', len(methods) + 2, 3))
    blob = b'\0'
    version = b'v4.0.30319\0\0'
    header = bytearray(b'BSJB' + struct.pack('<HHII', 1, 1, 0, len(version)) + version)
    header.extend(struct.pack('<HH', 0, 3))
    start = len(header) + 12 + 20 + 16
    header.extend(struct.pack('<II', start, len(tables)) + b'#~\0\0')
    header.extend(struct.pack('<II', start + len(tables), len(strings)) + b'#Strings\0\0\0\0')
    header.extend(struct.pack('<II', start + len(tables) + len(strings), len(blob)) + b'#Blob\0\0\0')
    metadata = header + tables + strings + blob
    data = bytearray(0x400 + len(metadata))
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 0x3c, 0x80)
    data[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<HH', data, 0x84, 0x14c, 1)
    struct.pack_into('<H', data, 0x94, 224)
    struct.pack_into('<I', data, 0x98, 0x10b)
    struct.pack_into('<I', data, 0x98 + 92, 16)
    struct.pack_into('<II', data, 0x98 + 96 + 14 * 8, 0x2000, 72)
    struct.pack_into('<IIII', data, 0x98 + 224 + 8, len(data) - 0x200, 0x2000, len(data) - 0x200, 0x200)
    struct.pack_into('<II', data, 0x208, 0x2200, len(metadata))
    data[0x400:] = metadata
    return data


def local_extension_marker_fixture(variant='static'):
    """CLI rows for a local marker definition and exact static C#14 grouping."""
    strings = bytearray(b'\0')
    def string(value):
        if not value:
            return 0
        index = len(strings)
        strings.extend(value.encode() + b'\0')
        return index

    blob = bytearray(b'\0')
    def signature(value):
        assert len(value) < 128
        index = len(blob)
        blob.extend(bytes((len(value),)) + value)
        return index

    marker = '<M>$' + 'A' * 32
    group = '<G>$' + 'B' * 32
    marker_ctor = signature(b'\x20\x01\x01\x0e' if variant != 'bad_ctor' else b'\x20\x00\x01')
    legacy_ctor = signature(b'\x20\x00\x01')
    legacy_sig = signature(b'\x00\x01\x01\x0e')
    modern_sig = signature(b'\x00\x01\x08\x08' if variant != 'generic' else b'\x10\x01\x01\x08\x1e\x00')
    receiver_sig = signature(b'\x00\x01\x01\x0e')
    legacy_value = signature(b'\x01\x00\x00\x00')
    payload = b'\x01\x00\x24' + marker.encode('ascii') + b'\x00\x00'
    if variant == 'bad_payload':
        payload += b'\0'
    elif variant == 'wrong_marker':
        payload = b'\x01\x00\x24' + ('<M>$' + 'C' * 32).encode('ascii') + b'\x00\x00'
    marker_value = signature(payload)
    property_sig = signature(b'\x08\x00\x08')
    namespace = 'System.Runtime.CompilerServices'
    refs = [('System', 'Object'), ('System', 'Attribute')]
    type_rows = [('', '<Module>', 0, 0, 1),
                 ('System', 'Object', 1, 0, 1),
                 (namespace, 'ExtensionMarkerAttribute', 0x100100, 9, 1),
                 (namespace, 'ExtensionAttribute', 0x100100, 9, 2),
                 ('Library', 'Extensions', 0x100181, 5, 3),
                 ('', group if variant != 'bad_group' else 'UnprovedGroup', 0x502, 5, 5),
                 ('', marker, 0x582, 5, 6)]
    methods = [(0x1886, '.ctor', marker_ctor), (0x1886, '.ctor', legacy_ctor),
               (0x96, 'VisitLegacy', legacy_sig),
               (0x96, 'Cast' if variant == 'linq_name' else 'VisitModern' if variant != 'no_impl' else 'Other', modern_sig),
               (0x86 if variant == 'instance' else 0x96, 'Cast' if variant == 'linq_name' else 'VisitModern', modern_sig),
               (0x896, '<Extension>$' if variant != 'bad_receiver' else 'Other', receiver_sig)]
    attrs = [(3 << 5, (2 << 3) | 2, legacy_value)]  # local legacy MethodDef ctor
    memberrefs = []
    if variant != 'unused':
        parent, ctor = (5 << 5), (1 << 3) | 2
        if variant == 'type_target':
            parent = (6 << 5) | 3
        elif variant == 'property_target':
            parent = (1 << 5) | 9
        elif variant == 'unknown_ctor':
            ctor = (99 << 3) | 2
        elif variant == 'memberref_ctor':
            memberrefs.append(((3 << 3) | 0, '.ctor', marker_ctor))
            ctor = (1 << 3) | 3
        attrs.append((parent, ctor, marker_value))
    nested = [(6, 5), (7, 6 if variant != 'bad_nesting' else 5)]
    if variant == 'duplicate_nesting':
        nested.append((7, 5))
    records = {
        1: [struct.pack('<HHH', 0, string(name), string(ns)) for ns, name in refs],
        2: [struct.pack('<IHHHHH', flags, string(name), string(ns), base, 1,
                        0 if variant == 'bad_method_list' and name == group else start)
            for ns, name, flags, base, start in type_rows],
        6: [struct.pack('<IHHHHH', 0, 0, flags, string(name), sig, 1) for flags, name, sig in methods],
        10: [struct.pack('<HHH', parent, string(name), sig) for parent, name, sig in memberrefs],
        12: [struct.pack('<HHH', parent, ctor, value) for parent, ctor, value in attrs],
        41: [struct.pack('<HH', child, parent) for child, parent in nested],
    }
    if variant == 'property_target':
        records[21] = [struct.pack('<HH', 6, 1)]
        records[23] = [struct.pack('<HHH', 0, string('VisitModern'), property_sig)]
    tables = bytearray(struct.pack('<IBBBBQQ', 0, 2, 0, 0, 1,
                                   sum(1 << tag for tag in records), 0))
    for tag in sorted(records):
        tables.extend(struct.pack('<I', len(records[tag])))
    for tag in sorted(records):
        tables.extend(b''.join(records[tag]))
    version = b'v4.0.30319\0\0'
    header = bytearray(b'BSJB' + struct.pack('<HHII', 1, 1, 0, len(version)) + version)
    header.extend(struct.pack('<HH', 0, 3))
    start = len(header) + 12 + 20 + 16
    header.extend(struct.pack('<II', start, len(tables)) + b'#~\0\0')
    header.extend(struct.pack('<II', start + len(tables), len(strings)) + b'#Strings\0\0\0\0')
    header.extend(struct.pack('<II', start + len(tables) + len(strings), len(blob)) + b'#Blob\0\0\0')
    metadata = header + tables + strings + blob
    data = bytearray(0x400 + len(metadata))
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 0x3c, 0x80)
    data[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<HH', data, 0x84, 0x14c, 1)
    struct.pack_into('<H', data, 0x94, 224)
    struct.pack_into('<H', data, 0x98, 0x10b)
    struct.pack_into('<I', data, 0x98 + 92, 16)
    struct.pack_into('<II', data, 0x98 + 96 + 14 * 8, 0x2000, 72)
    struct.pack_into('<IIII', data, 0x98 + 224 + 8, len(data) - 0x200, 0x2000, len(data) - 0x200, 0x200)
    struct.pack_into('<II', data, 0x208, 0x2200, len(metadata))
    data[0x400:] = metadata
    return data


def concrete_dictionary_fixture(variant='exact'):
    """Tiny CLI fixture for concrete nested enumerator return and Current."""
    strings, blobs = bytearray(b'\0'), bytearray(b'\0')
    def string(value):
        if not value:
            return 0
        offset = len(strings)
        strings.extend(value.encode() + b'\0')
        return offset
    def signature(value):
        offset = len(blobs)
        blobs.extend(bytes((len(value),)) + value)
        return offset
    generic = b'\x15\x11\x0d\x02\x13\x00\x13\x01'  # TypeRef 3, VAR0/VAR1
    if variant == 'wrong_slots':
        generic = generic[:-1] + b'\x00'
    # TypeDef 3 is the Dictionary's nested Enumerator.
    result = b'\x20\x00\x15\x11\x0c\x02\x13\x00\x13\x01'
    if variant == 'wrong_enumerator':
        result = result[:4] + b'\x0d' + result[5:]
    if variant == 'reference_enumerator':
        result = result[:3] + b'\x12' + result[4:]
    methods = [(6, 'GetEnumerator', result),
               (6, 'MoveNext', b'\x20\x00\x02' if variant != 'wrong_move' else b'\x20\x00\x08'),
               (0x806 if variant != 'private_getter' else 0x801, 'get_Current', b'\x20\x00' + generic)]
    type_rows = [('', '<Module>', 0, 0, 1),
                 ('System.Collections.Generic', 'Dictionary' + chr(96) + '2', 1, 5, 1),
                 ('', 'Enumerator', 2 if variant != 'private_nested' else 3, 9, 2)]
    properties = [(3, 1)]
    records = {
        1: [struct.pack('<HHH', 0, string(name), string(ns)) for ns, name in (
                ('System', 'Object'), ('System', 'ValueType'), ('System.Collections.Generic', 'KeyValuePair' + chr(96) + '2'))],
        2: [struct.pack('<IHHHHH', flags, string(name), string(ns), base, 1, start)
            for ns, name, flags, base, start in type_rows],
        6: [struct.pack('<IHHHHH', 0, 0, flags, string(name), signature(sig), 1)
            for flags, name, sig in methods],
        21: [struct.pack('<HH', owner,start) for owner,start in properties],
        23: [struct.pack('<HHH', 0, string('Current'), signature(b'\x28\x00' +
                  (generic if variant != 'wrong_property' else generic[:-1] + b'\x00')))],
        24: [struct.pack('<HHH', 2, 3 if variant != 'wrong_accessor' else 2, 3)],
        41: [struct.pack('<HH', 3, 2 if variant != 'wrong_parent' else 1)],
        42: [struct.pack('<HHHH', position, 0, owner << 1, string('T' + str(position)))
             for owner,position in ((2,0),(2,1),(3,0),(3,1 if variant != 'wrong_arity' else 2))]
    }
    if variant == 'no_accessor':
        del records[24]
    if variant.startswith('projection_'):
        defect = variant.removeprefix('projection_')
        value = b'\x15\x12\x0c\x02\x13\x00\x13\x01'
        getter = value if defect != 'getter_slot' else value[:-1] + b'\x00'
        prop = value if defect != 'property_slot' else value[:-1] + b'\x00'
        child_flags = 3 if defect == 'private' else 2
        records[1].append(struct.pack('<HHH', 0, string('IEnumerable' + chr(96) + '1'),
                                      string('System.Collections.Generic')))
        records[2][-1] = struct.pack('<IHHHHH', child_flags, string('ValueCollection'), 0,
                                     5 if defect != 'base' else 9, 1, 2)
        records[6] = [
            struct.pack('<IHHHHH', 0, 0, 0x806 if defect != 'static' else 0x816,
                        string('get_Values'), signature(b'\x20\x00' + getter), 1),
            struct.pack('<IHHHHH', 0, 0, 6, string('Visit' if defect == 'collision' else 'Count'),
                        signature(b'\x20\x00\x08'), 1)]
        records[9] = [struct.pack('<HH', 3, 6)]  # TypeSpec row1
        records[21] = [struct.pack('<HH', 2, 1)]
        records[23] = [struct.pack('<HHH', 0, string('Values'), signature(b'\x28\x00' + prop))]
        records[24] = [struct.pack('<HHH', 2, 1 if defect != 'accessor' else 2, 3)]
        records[27] = [struct.pack('<H', signature(b'\x15\x12\x11\x01\x13' +
                                                 (b'\x01' if defect != 'interface_slot' else b'\x00')))]
        if defect == 'owner':
            records[41] = [struct.pack('<HH', 3, 1)]
        elif defect == 'arity':
            records[42][-1] = struct.pack('<HHHH', 2, 0, 3 << 1, string('T2'))
    if variant.startswith('nominal_'):
        defect = variant.removeprefix('nominal_')
        records[1] = [struct.pack('<HHH', 0, string(name), string(ns)) for ns, name in (
            ('System', 'Object'), ('Vendor', 'Node'), ('Vendor', 'Other'))]
        records[2] = [struct.pack('<IHHHHH', flags, string(name), string(ns), base, 1, start)
                      for ns,name,flags,base,start in (
            ('', '<Module>', 0, 0, 1), ('Vendor', 'Collection', 1, 5, 1),
            ('', 'Cursor', 3 if defect == 'private_nested' else 2,
             5 if defect != 'wrong_base' else 9, 2))]
        result = b'\x20\x00\x12\x0c' if defect != 'wrong_result' else b'\x20\x00\x12\x09'
        current = b'\x12\x09'
        records[6] = [struct.pack('<IHHHHH', 0, 0, flags, string(name), signature(sig), 1)
                      for flags,name,sig in (
            (6 if defect != 'static' else 0x16, 'GetEnumerator', result),
            (6, 'MoveNext', b'\x20\x00\x02' if defect != 'wrong_move' else b'\x20\x00\x08'),
            (0x806 if defect != 'private_getter' else 0x801, 'get_Current', b'\x20\x00' + current))]
        records[21] = [struct.pack('<HH', 3, 1)]
        records[23] = [struct.pack('<HHH', 0, string('Current'), signature(
            b'\x28\x00' + (current if defect != 'wrong_property' else b'\x12\x0d')))]
        records[24] = [struct.pack('<HHH', 2, 3 if defect != 'wrong_accessor' else 2, 3)]
        records[41] = [struct.pack('<HH', 3, 2 if defect != 'wrong_parent' else 1)]
        del records[42]
        if defect == 'generic':
            records[42] = [struct.pack('<HHHH', 0, 0, 3 << 1, string('T'))]
        if defect == 'no_accessor':
            del records[24]
    tables = bytearray(struct.pack('<IBBBBQQ', 0, 2, 0, 0, 1, sum(1 << tag for tag in records), 0))
    for tag in sorted(records):
        tables.extend(struct.pack('<I', len(records[tag])))
    for tag in sorted(records):
        tables.extend(b''.join(records[tag]))
    version = b'v4.0.30319\0\0'
    header = bytearray(b'BSJB' + struct.pack('<HHII', 1, 1, 0, len(version)) + version)
    header.extend(struct.pack('<HH', 0, 3))
    start = len(header) + 12 + 20 + 16
    header.extend(struct.pack('<II', start, len(tables)) + b'#~\0\0')
    header.extend(struct.pack('<II', start + len(tables), len(strings)) + b'#Strings\0\0\0\0')
    header.extend(struct.pack('<II', start + len(tables) + len(strings), len(blobs)) + b'#Blob\0\0\0')
    metadata = header + tables + strings + blobs
    data = bytearray(0x400 + len(metadata))
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 0x3c, 0x80)
    data[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<HH', data, 0x84, 0x14c, 1)
    struct.pack_into('<H', data, 0x94, 224)
    struct.pack_into('<I', data, 0x98, 0x10b)
    struct.pack_into('<I', data, 0x98 + 92, 16)
    struct.pack_into('<II', data, 0x98 + 96 + 14 * 8, 0x2000, 72)
    struct.pack_into('<IIII', data, 0x98 + 224 + 8, len(data) - 0x200, 0x2000, len(data) - 0x200, 0x200)
    struct.pack_into('<II', data, 0x208, 0x2200, len(metadata))
    data[0x400:] = metadata
    return data


class AssemblyTypeTests(unittest.TestCase):
    def test_captured_linq_any_toarray_metadata_cache_roundtrip_and_strict_slot(self):
        import json
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache, _decode
        path = Path(__file__).with_name('tests') / 'binding' / 'captured_source_tolist_any_member.json'
        selected = json.loads(path.read_text())
        names = ('System.Linq.Enumerable', 'System.Linq.Queryable', 'System.Linq.ParallelEnumerable')
        payload = {name: selected[name] for name in names}
        types, _ = _decode(json.dumps([payload, None, None, None]), False)
        for name in names:
            self.assertIn('Any', types[name][31])
        self.assertIn('ToArray', types[names[0]][31])
        self.assertIn('ToArray', types[names[2]][31])
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', set(), types, None)
            self.assertEqual(cache.get('hash', set()), (types, None))
        for key, invalid in (
                ('Other', [[1, '#bool', ['System.Collections.IEnumerable']]]),
                ('Any', []), ('Any', [[True, '#bool', []]]),
                ('ToArray', [[1, 42, []]]), ('ToArray', [[1, '$0[]', [False]]])):
            changed = json.loads(json.dumps(payload))
            changed[names[0]][31][key] = invalid
            with self.assertRaises(ValueError):
                _decode(json.dumps([changed, None, None, None]), False)

    def test_list_array_result_cache_requires_exact_var_slot(self):
        import json
        import sqlite3
        from pathlib import Path
        from csharp_assembly_cache import AssemblyMetadataCache, _immutable
        name = 'System.Collections.Generic.List' + chr(96) + '1'
        raw = json.loads((Path(__file__).parent / 'tests/binding/external_list_instance_array_argument.json').read_text())[name]
        info = tuple(frozenset(value) if i in (2, 12, 15) else _immutable(value)
                     for i, value in enumerate(raw))
        self.assertEqual(info[49], {'ToArray': 0})
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            names = {'ToArray'}
            cache.put('hash', names, {name: info}, set())
            self.assertEqual(cache.get('hash', names), ({name: info}, set()))
            invalid = info[:49] + ({'ToArray': True},)
            cache.put('bad', names, {name: invalid}, set())
            self.assertIsNone(cache.get('bad', names))

    def test_inherited_same_name_point_to_client_requires_exact_nominal_call(self):
        import json
        import runpy
        from csharp_syntax import parse_source
        root = Path(__file__).parent
        fixture = root / 'tests/python-binding/inherited_same_name_external_point_to_client.cs.fixture'
        self.assertEqual(runpy.run_path(str(root / 'tools/test-binding-cases.py'))['run_case'](fixture), 4)
        raw = json.loads(fixture.with_suffix('').with_suffix('.json').read_text())
        metadata = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                    for name, (kind, bases, members, indexer, *rest) in raw.items()}
        bindings = ReceiverBindings(['Demo.Group', 'Demo.Caller'], external_types=metadata)
        bindings.add_type('Demo.Group', 'class', True, ('Demo.Group', 'external::System.Windows.Forms.GroupBox'))
        bindings.add_type('Demo.Caller', 'class', True, ('Demo.Caller', 'external::System.Windows.Forms.UserControl'))
        point = '@external::System.Drawing.Point'
        self.assertTrue(bindings.source_class_point_to_client_value_read('Demo.Group', 'PointToClient', point))
        self.assertFalse(bindings.source_class_point_to_client_value_read('Demo.Group', 'PointToClient', '@external::System.Drawing.Size'))
        self.assertFalse(bindings.source_class_point_to_client_value_read('Demo.Group', 'PointToClient', None))
        control = 'System.Windows.Forms.Control'
        exact = metadata[control]
        metadata[control] = exact[:11] + ({},) + exact[12:]
        self.assertFalse(bindings.source_class_point_to_client_value_read('Demo.Group', 'PointToClient', point))
        metadata[control] = exact
        bindings.method_returns['Demo.Group', 'PointToClient'] = None
        self.assertFalse(bindings.source_class_point_to_client_value_read('Demo.Group', 'PointToClient', point))
        # A same-name local/parameter can't be treated as the static Cursor type.
        source = b'class Caller { void Run(object Cursor) { X.PointToClient(Cursor.Position); } }'
        codec, tree = parse_source(source)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        invocation = method.child_by_field_name('body').named_children[0].named_children[0]
        self.assertIsNone(bindings.point_to_client_argument(invocation, method, 'Demo.Caller', source, codec, {}))

    def test_source_class_external_nested_getter_read_requires_exact_property_metadata(self):
        import json
        raw = json.loads((Path(__file__).parent / 'tests/binding/inherited_same_name_external_nested_getter.json').read_text())
        metadata = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                    for name, (kind, bases, members, indexer, *rest) in raw.items()}
        source = 'Demo.Entries'
        child, parent = ('System.Collections.Specialized.' + name for name in
                         ('NameValueCollection', 'NameObjectCollectionBase'))
        bindings = ReceiverBindings([source], external_types=metadata)
        bindings.add_type(source, 'class', True, (source, 'external::' + child))
        self.assertTrue(bindings.source_class_external_nominal_getter_exists(source, 'Keys'))
        self.assertIsNone(bindings.source_class_external_getter(source, 'Keys', source))
        row = metadata[parent]
        metadata[parent] = row[:24]
        self.assertFalse(bindings.source_class_external_nominal_getter_exists(source, 'Keys'))
        metadata[parent] = row
        bindings.method_returns[source, 'Keys'] = None
        self.assertFalse(bindings.source_class_external_nominal_getter_exists(source, 'Keys'))
        del bindings.method_returns[source, 'Keys']
        bindings.incomplete_type_bases.add(source)
        self.assertFalse(bindings.source_class_external_nominal_getter_exists(source, 'Keys'))
        bindings.incomplete_type_bases.clear()
        metadata[child] = ('class', (parent,), frozenset({'Keys'}), '')
        self.assertFalse(bindings.source_class_external_nominal_getter_exists(source, 'Keys'))
        del metadata[child]
        self.assertFalse(bindings.source_class_external_nominal_getter_exists(source, 'Keys'))

    def test_concrete_dictionary_projection_requires_exact_nested_class_and_slot(self):
        from csharp_assembly_cache import AssemblyMetadataCache
        from csharp_syntax import parse_source
        definition = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        names = {'Values', 'Visit'}
        metadata = assembly_types(concrete_dictionary_fixture('projection_exact'), names)
        self.assertEqual(metadata[definition][27], {'DictionaryValues': (1, ('Count',))})
        for defect in ('getter_slot', 'property_slot', 'interface_slot', 'private',
                       'static', 'base', 'accessor', 'owner', 'arity'):
            with self.subTest(defect=defect):
                info = assembly_types(concrete_dictionary_fixture('projection_' + defect), names)[definition]
                self.assertTrue(len(info) <= 27 or 'DictionaryValues' not in info[27])
        collision = assembly_types(concrete_dictionary_fixture('projection_collision'), names)
        self.assertEqual(collision[definition][27], {'DictionaryValues': (1, ('Visit',))})
        metadata['System.Object'] = ('class', (), frozenset(), '')
        raw = b'class C { void Run(Layout value) { value.Values.Visit(item => item.Name); } }'
        codec, tree = parse_source(raw)
        method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
        invocation = method.child_by_field_name('body').named_children[0].named_children[0]
        projection = invocation.child_by_field_name('function').child_by_field_name('expression')
        layout = 'Layout'
        bindings = ReceiverBindings(['C', layout], external_types=metadata)
        base = (layout, 'external::' + definition + '<#string,global::Layout>')
        bindings.add_type('C', 'class', None, None)
        bindings.add_type(layout, 'class', True, base)
        bindings.type_bases[layout] = [base]
        def resolve_projection(operation='Visit'):
            return bindings.concrete_dictionary_projection_element(projection, operation, method, 'C', raw, codec, {})
        self.assertEqual(resolve_projection(), ('Values', 'global::Layout'))
        self.assertIsNone(resolve_projection('Count'))
        bindings.members[(layout, 'Values')] = (layout, '#string')
        self.assertIsNone(resolve_projection())
        del bindings.members[(layout, 'Values')]
        bindings.incomplete_type_bases.add(layout)
        self.assertIsNone(resolve_projection())
        bindings.incomplete_type_bases.clear()
        info = metadata[definition]
        metadata[definition] = collision[definition]
        self.assertIsNone(resolve_projection())
        metadata[definition] = info
        import sqlite3
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', names, {definition: info}, set())
            self.assertEqual(cache.get('hash', names), ({definition: info}, set()))

    def test_rectangle_vector_metadata_cache_retains_exact_required_groups(self):
        import json
        import sqlite3
        from pathlib import Path
        from csharp_assembly_cache import AssemblyMetadataCache, _immutable
        raw = json.loads((Path(__file__).parent / 'tests/python-binding/rectangle_show_receiver.json').read_text())
        names = {'ExternalDisplay.ToolTip', 'System.Windows.Forms.Control', 'System.Drawing.Rectangle'}
        rows = {name: tuple(frozenset(value) if i in (2, 12, 15) else _immutable(value)
                           for i, value in enumerate(raw[name])) for name in names}
        self.assertEqual(len(rows['ExternalDisplay.ToolTip'][48]['Show']), 3)
        self.assertEqual(rows['System.Drawing.Rectangle'][21]['Empty'], '@external::System.Drawing.Rectangle')
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            names = {'Show', 'RectangleToScreen', 'Empty'}
            cache.put('hash', names, rows, set())
            self.assertEqual(cache.get('hash', names), (rows, set()))

    def test_parallel_for_signature_cache_retains_complete_overloads(self):
        import json
        import sqlite3
        from pathlib import Path
        from csharp_assembly_cache import AssemblyMetadataCache, _immutable
        name = 'System.Threading.Tasks.Parallel'
        raw = json.loads((Path(__file__).parent / 'tests/binding/source_named_tuple_list_parallel.json').read_text())[name]
        info = tuple(frozenset(value) if i in (2, 12, 15) else _immutable(value)
                     for i, value in enumerate(raw))
        self.assertEqual(len(info[45]['For']), 12)
        self.assertIn((0, 'System.Threading.Tasks.ParallelLoopResult',
                       ('#int', '#int', 'System.Threading.Tasks.ParallelOptions', 'System.Action' + chr(96) + '1<#int>')),
                      info[45]['For'])
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            names = {'For'}
            cache.put('hash', names, {name: info}, set())
            self.assertEqual(cache.get('hash', names), ({name: info}, set()))

    def test_reflection_attribute_signature_cache_preserves_constraint_and_multiplicity(self):
        import json
        import sqlite3
        from pathlib import Path
        from csharp_assembly_cache import AssemblyMetadataCache
        from csharp_assembly_types import ExtensionInventory
        name = 'System.Reflection.CustomAttributeExtensions'
        raw = json.loads((Path(__file__).parent / 'tests/binding/reflection_attribute_callback_result.json').read_text())[name]
        info = tuple(frozenset(value) if i in (2, 12, 15) else
                     __import__('csharp_assembly_cache')._immutable(value) for i, value in enumerate(raw))
        signatures = info[42]['GetCustomAttribute']
        self.assertEqual(len(signatures), 12)
        self.assertIn((1, '$0:Attribute', ('System.Reflection.MemberInfo',)), signatures)
        inventory = ExtensionInventory()
        inventory.record('GetCustomAttribute', 'System.Reflection')
        inventory.exact_shapes['GetCustomAttribute'] = ['System.Reflection|' + name] * len(signatures)
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            names = {'GetCustomAttribute'}
            cache.put('hash', names, {name: info}, inventory)
            types, recovered = cache.get('hash', names)
            self.assertEqual(types, {name: info})
            self.assertEqual(recovered.exact_shapes, inventory.exact_shapes)

    def test_inherited_protected_required_overload_zero_receiver(self):
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache
        names = {'Open', 'op_Implicit'}
        parent, child = 'Example.Dialog', 'Example.Child'
        types = assembly_types(zero_overload_fixture('protected'), names)
        self.assertEqual(types[parent][41], {'Open': (0, 1)})
        self.assertFalse(types[parent][33])
        types[child] = ('class', (parent,), frozenset({'Open'}), '') + types[parent][4:41] + ({'Open': (1,)},)
        reference = ('', 'external::' + child)
        bindings = ReceiverBindings([], external_types=types)
        self.assertTrue(bindings.same_external_value_member(reference, reference, 'Open', True, 0))
        self.assertFalse(bindings.same_external_value_member(reference, reference, 'Open', True, 1))
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', names, types, set())
            self.assertEqual(cache.get('hash', names), (types, set()))
        for mode in ('static', 'private', 'optional', 'default', 'params', 'unknown', 'duplicate', 'missing', 'attributed'):
            with self.subTest(mode=mode):
                bad = assembly_types(zero_overload_fixture(mode), names)
                self.assertTrue(len(bad[parent]) <= 41 or 'Open' not in bad[parent][41])
                bad[child] = types[child]
                self.assertFalse(ReceiverBindings([], external_types=bad).same_external_value_member(
                    reference, reference, 'Open', True, 0))
        del types['System.Object']
        self.assertFalse(bindings.same_external_value_member(reference, reference, 'Open', True, 0))

    def test_mixed_zero_overload_same_name_receiver_requires_complete_required_formals(self):
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache
        names = {'Open'}
        parent = 'Example.Dialog'
        child = 'Example.Child'
        types = assembly_types(zero_overload_fixture(), names)
        self.assertEqual(types[parent][33], {'Open': (0, 1)})
        self.assertNotIn('Open', types[parent][12])  # legacy all-zero meaning unchanged
        types[child] = ('class', (parent,), frozenset(), '')
        reference = ('', 'external::' + child)
        bindings = ReceiverBindings([], external_types=types)
        self.assertTrue(bindings.same_external_value_member(reference, reference, 'Open', True, 0))
        self.assertFalse(bindings.same_external_value_member(reference, reference, 'Open', True, 1))
        self.assertFalse(bindings.same_external_value_member(reference, ('', 'external::' + parent), 'Open', True, 0))
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', names, types, set())
            self.assertEqual(cache.get('hash', names), (types, set()))
        for mode in ('static', 'private', 'optional', 'default', 'params', 'unknown', 'duplicate', 'missing', 'attributed'):
            with self.subTest(mode=mode):
                bad = assembly_types(zero_overload_fixture(mode), names)
                bad[child] = types[child]
                self.assertTrue(len(bad[parent]) <= 33 or 'Open' not in bad[parent][33])
                if mode != 'duplicate':  # pre-existing legacy all-zero metadata is unchanged
                    self.assertFalse(ReceiverBindings([], external_types=bad).same_external_value_member(
                        reference, reference, 'Open', True, 0))
        types['System.Object'] = ('class', (), frozenset({'Open'}), '')
        self.assertFalse(bindings.same_external_value_member(reference, reference, 'Open', True, 0))
        del types['System.Object']
        self.assertFalse(bindings.same_external_value_member(reference, reference, 'Open', True, 0))

    def test_nominal_nested_enumerator_requires_complete_cli_pattern(self):
        from csharp_assembly_cache import AssemblyMetadataCache
        import sqlite3
        names = {'GetEnumerator', 'Current', 'op_Implicit'}
        definition = 'Vendor.Collection'
        info = assembly_types(concrete_dictionary_fixture('nominal_exact'), names)[definition]
        self.assertEqual(info[51], {'ForeachCurrent': '@external::Vendor.Node'})
        for defect in ('private_nested', 'wrong_base', 'wrong_result', 'static', 'wrong_move',
                       'private_getter', 'wrong_property', 'wrong_accessor', 'wrong_parent',
                       'generic', 'no_accessor'):
            with self.subTest(defect=defect):
                entry = assembly_types(concrete_dictionary_fixture('nominal_' + defect), names)[definition]
                self.assertTrue(len(entry) <= 51 or not entry[51])
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', names, {definition: info}, set())
            self.assertEqual(cache.get('hash', names), ({definition: info}, set()))

    def test_concrete_dictionary_enumerator_requires_exact_nested_pattern(self):
        from csharp_assembly_cache import AssemblyMetadataCache
        definition = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        names = {'GetEnumerator', 'Current', 'Value'}
        metadata = assembly_types(concrete_dictionary_fixture(), names)
        self.assertEqual(metadata[definition][27], {'ForeachCurrent': (pair, (0, 1))})
        for invalid in ('wrong_slots', 'wrong_enumerator', 'reference_enumerator',
                        'wrong_move', 'private_getter', 'private_nested', 'wrong_parent',
                        'wrong_arity', 'wrong_property', 'wrong_accessor', 'no_accessor'):
            with self.subTest(invalid=invalid):
                info = assembly_types(concrete_dictionary_fixture(invalid), names)[definition]
                self.assertTrue(len(info) <= 27 or 'ForeachCurrent' not in info[27])
        metadata[pair] = ('struct', ('System.ValueType',), frozenset({'Value'}), '', {}, {},
                          (), (None, ()), {'Value': 1})
        bindings = ReceiverBindings(['Demo.Entry'], external_types=metadata)
        reference = ('Demo.C', 'external::' + definition + '<#int,global::Demo.Entry>')
        expected = ('Demo.C', 'external::' + pair + '<#int,global::Demo.Entry>')
        self.assertEqual(bindings.concrete_dictionary_foreach_reference(reference), expected)
        self.assertEqual(bindings.key_value_pair_getter_reference(expected, 'Value'), ('Demo.C', 'global::Demo.Entry'))
        self.assertIsNone(bindings.concrete_dictionary_foreach_reference(
            ('Demo.C', 'external::' + definition + '<#int,!T>')))
        info = metadata[definition]
        metadata[definition] = info[:27] + ({'ForeachCurrent': (pair, (1, 0))},)
        self.assertIsNone(bindings.concrete_dictionary_foreach_reference(reference))
        metadata[definition] = info
        import sqlite3
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', names, {definition: info}, set())
            self.assertEqual(cache.get('hash', names), ({definition: info}, set()))

    def test_external_nested_name_absence_requires_complete_cli_inventory(self):
        metadata = assembly_types(managed_fixture(nested_table=True), {'op_Implicit'})
        self.assertEqual(metadata['Example.Base'][15], frozenset({'Hidden'}))
        self.assertEqual(metadata['Example.Derived'][15], frozenset())
        bindings = ReceiverBindings([], external_types=metadata)
        ref = ('C', 'external::Example.Derived')
        self.assertFalse(bindings.external_nested_type_absent(ref, 'Hidden'))
        self.assertTrue(bindings.external_nested_type_absent(ref, 'Other'))
        legacy = assembly_types(managed_fixture(nested_table=True), {'Reserved'})
        self.assertFalse(ReceiverBindings([], external_types=legacy).external_nested_type_absent(ref, 'Other'))
        self.assertEqual(assembly_types(managed_fixture(generic=True, nested_table=True), {'op_Implicit'})['Example.Base'][15],
                         frozenset({'Hidden'}))

    def test_external_class_incompatibility_requires_both_complete_operator_free_chains(self):
        def entry(base, implicit=False, kind='class'):
            return (kind, (base,) if base else (), frozenset(), '', {}, {}, (), (None, ()),
                    {}, None, None, {}, frozenset(), None, implicit)
        types = {
            'System.Object': entry(None),
            'Example.Base': entry('System.Object'),
            'Example.Derived': entry('Example.Base'),
            'Example.Other': entry('System.Object'),
        }
        bindings = ReceiverBindings([], external_types=types)
        derived, base, other = ('@external::Example.' + name for name in ('Derived', 'Base', 'Other'))
        self.assertTrue(bindings.impossible_external_class_conversion(derived, other))
        self.assertFalse(bindings.impossible_external_class_conversion(derived, base))
        self.assertFalse(bindings.impossible_external_class_conversion(derived, derived))
        for owner, replacement in (
                ('Example.Base', entry('System.Object', True)),
                ('Example.Other', entry('System.Object', True)),
                ('Example.Other', entry('System.Object')[:14]),
                ('Example.Other', entry('System.Object', kind='interface')),
                ('Example.Other', entry('Missing')),
                ('Example.Other', entry('Example.Other'))):
            original = types[owner]
            types[owner] = replacement
            self.assertFalse(bindings.impossible_external_class_conversion(derived, other))
            types[owner] = original
        bindings.types.add('Example.Other')
        self.assertFalse(bindings.impossible_external_class_conversion(derived, other))

    def test_intrinsic_scalar_external_nominal_incompatibility_requires_exact_operator_evidence(self):
        def entry(kind, base=None, implicit=False):
            return (kind, (base,) if base else (), frozenset(), '', {}, {}, (), (None, ()),
                    {}, None, None, {}, frozenset(), None, implicit, frozenset())
        span = '@external::System.ReadOnlySpan' + chr(96) + '1<#char>'
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        list_type = '@external::' + list_name + '<#object>'
        string = entry('class', 'System.Object', True) + (
            None, None, {}, None, {}, {}, None, {'op_Implicit(string)': span})
        metadata = {
            'System.Object': entry('class'),
            'System.ValueType': entry('class', 'System.Object'),
            'System.String': string,
            'System.Int32': entry('struct', 'System.ValueType'),
            'System.Int64': entry('struct', 'System.ValueType'),
            'System.DateTime': entry('struct', 'System.ValueType'),
            'System.Data.DataRow': entry('class', 'System.Object'),
            list_name: entry('class', 'System.Object'),
            'Example.Convertible': entry('class', 'System.Object', True),
            'Example.ConvertibleStruct': entry('struct', 'System.ValueType', True),
            'Example.Interface': entry('interface'),
            'Example.UnknownBase': entry('class', 'Example.Unknown'),
            'Example.Unscanned': entry('struct', 'System.ValueType')[:14],
        }
        b = ReceiverBindings([], external_types=metadata)
        prove = b.impossible_scalar_external_nominal_conversion
        from csharp_scalar_binding import InterpolatedStringValue
        self.assertFalse(prove(InterpolatedStringValue('string'), '@external::System.DateTime'))
        self.assertFalse(prove(InterpolatedStringValue('string'), list_type))
        for source, target in (('string', '@external::System.DateTime'), ('string', list_type),
                               ('int', list_type), ('long', '@external::System.Data.DataRow')):
            self.assertTrue(prove(source, target))
        for source, target in (
                ('string', span), ('null', list_type), ('int', '@external::System.Int64'),
                ('string', '@external::System.Nullable' + chr(96) + '1<external::System.DateTime>'),
                ('string', '@external::Example.Convertible'),
                ('string', '@external::Example.ConvertibleStruct'),
                ('int', '@external::Example.Convertible'),
                ('string', '@external::Example.Interface'),
                ('string', '@external::Example.UnknownBase'),
                ('string', '@external::Example.Unscanned'),
                ('string', '@external::Example.Unknown'),
                ('int', '@external::System.Object'),
                ('int', '@external::System.ValueType'),
                ('int', '@external::System.Enum'),
                ('string', '@external::System.String'),
                ('decimal', list_type),
                ('string', '@external::' + list_name + '<#object,#int>'),
                ('string', list_type + '[]')):
            self.assertFalse(prove(source, target))
        for replacement in (string[:16], entry('class', 'System.Object')[:14],
                            string[:23] + ({'op_Implicit(string)': '@external::Example.Convertible'},)):
            altered = dict(metadata, **{'System.String': replacement})
            self.assertFalse(ReceiverBindings([], external_types=altered).impossible_scalar_external_nominal_conversion(
                'string', '@external::System.DateTime'))
        b.types.add('System.DateTime')
        self.assertFalse(prove('string', '@external::System.DateTime'))

    def test_external_vector_incompatibility_requires_complete_operator_scan(self):
        clean = assembly_types(managed_fixture(), {'op_Implicit'})
        dirty = assembly_types(managed_fixture(implicit_operator=True), {'op_Implicit'})
        legacy = assembly_types(managed_fixture(), {'Reserved'})
        self.assertIs(clean['Example.Base'][14], False)
        self.assertIs(dirty['Example.Base'][14], True)
        self.assertEqual(len(legacy['Example.Base']), 7)
        actual = '@external::Example.Derived'
        for types, expected in ((clean, True), (dirty, False), (legacy, False)):
            bindings = ReceiverBindings([], external_types=types)
            self.assertEqual(bindings.impossible_external_array_conversion(actual, 'byte[]'), expected)
            self.assertEqual(bindings.impossible_external_array_conversion('byte[]', actual), expected)
            self.assertFalse(bindings.impossible_external_array_conversion('byte[]', '@external::System.Object'))
        missing = dict(clean)
        missing.pop('Example.Base')
        self.assertFalse(ReceiverBindings([], external_types=missing).impossible_external_array_conversion(actual, 'byte[]'))


    def test_constructor_callback_requires_exact_single_public_signature(self):
        name = 'Example.Generic' + chr(96) + '2'
        member_names = {'op_Implicit', 'Generic'}
        metadata = assembly_types(managed_fixture(generic=True, callback_ctor=True), member_names)
        self.assertEqual(metadata[name][16], 'string')
        for mode in ('trailing', 'nonvoid', 'private', 'static', 'ambiguous'):
            metadata = assembly_types(managed_fixture(generic=True, callback_ctor=mode), member_names)
            self.assertLess(len(metadata[name]), 17, mode)
        self.assertLess(len(assembly_types(managed_fixture(generic=True, callback_ctor=True),
                                          {'op_Implicit'})[name]), 17)

    def test_generic_enumerator_requires_exact_public_instance_zero_method(self):
        name = 'Example.Generic' + chr(96) + '2'
        info = assembly_types(managed_fixture(generic=True, generic_enumerator=True), {'GetEnumerator'})[name]
        self.assertEqual(info[13], ('Example.IEnumerable' + chr(96) + '1', (1,)))
        for mode in ('mvar', 'trailing', 'range', 'parameter', 'static', 'private', 'ambiguous', 'property'):
            invalid = assembly_types(managed_fixture(generic=True, generic_enumerator=mode), {'GetEnumerator'})[name]
            self.assertLess(len(invalid), 14, mode)

    def test_zero_arity_method_collision_requires_complete_exact_overload_set(self):
        name = 'Example.Generic' + chr(96) + '2'
        methods = {'Zero', 'NominalZero', 'MixedZero', 'StaticZero', 'PrivateZero', 'TrailingZero', 'PropertyCollision'}
        types = assembly_types(managed_fixture(generic=True, zero_methods=True), methods)
        info = types[name]
        self.assertEqual(info[12], frozenset({'Zero', 'NominalZero'}))
        for member in methods:
            self.assertTrue(ReceiverBindings.external_member_blocks(info, member, 0))
            self.assertEqual(ReceiverBindings.external_member_blocks(info, member, 1),
                             member not in ('Zero', 'NominalZero'))
        self.assertTrue(ReceiverBindings.external_member_blocks(info[:12], 'Zero', 1))

    def test_noncallable_property_requires_exact_nominal_proof_and_complete_non_delegate_chain(self):
        obj = ('class', (), frozenset(), '')
        prop = ('class', ('System.Object',), frozenset({'Cell'}), '', {}, {}, (), (None, ()),
                {}, None, None, {}, frozenset(), None, None, frozenset(), None, None, {},
                None, {}, {}, None, {}, {'Cell': '@external::Example.Cell'})
        types = {'System.Object': obj, 'Example.Cell': ('class', ('System.Object',), frozenset(), '')}
        bindings = ReceiverBindings([], external_types=types)
        # The member still blocks non-invocation access; only a call can
        # disregard this complete non-delegate property proof.
        self.assertTrue(bindings.external_invocation_member_blocks(prop, 'Cell', None))
        self.assertFalse(bindings.external_invocation_member_blocks(prop, 'Cell', 1))
        self.assertFalse(bindings.external_invocation_member_blocks(prop, 'Cell', 0))
        self.assertTrue(bindings.external_invocation_member_blocks(prop[:24], 'Cell', 1))
        self.assertTrue(bindings.external_invocation_member_blocks(
            prop[:24] + ({'Cell': '@external::System.Object'},), 'Cell', 1))
        types['Example.Cell'] = ('class', ('System.MulticastDelegate',), frozenset(), '')
        types['System.MulticastDelegate'] = ('class', ('System.Delegate',), frozenset(), '')
        types['System.Delegate'] = ('class', ('System.Object',), frozenset(), '')
        self.assertTrue(bindings.external_invocation_member_blocks(prop, 'Cell', 1))
        types['Example.Cell'] = ('class', ('Missing',), frozenset(), '')
        self.assertTrue(bindings.external_invocation_member_blocks(prop, 'Cell', 1))
        types['Example.Cell'] = ('class', ('Example.Cell',), frozenset(), '')
        self.assertTrue(bindings.external_invocation_member_blocks(prop, 'Cell', 1))
        types['Example.Cell'] = ('class', ('System.Object',), frozenset(), '')
        bindings.types.add('Example.Cell')
        self.assertTrue(bindings.external_invocation_member_blocks(prop, 'Cell', 1))

    def test_external_nominal_method_result_requires_known_return_and_applicable_signature(self):
        name = 'Example.Generic' + chr(96) + '2'
        types = assembly_types(managed_fixture(generic=True, scalar_methods=True), {'AddDays'})
        reference = '', 'external::' + name
        info = types[name]
        self.assertEqual(info[11]['AddDays'], ('@external::Example.Base', (('double',),)))
        bindings = ReceiverBindings([], external_types=types)
        self.assertEqual(bindings.external_nominal_method_result(reference, 'AddDays', ['int']),
                         ('', 'external::Example.Base'))
        self.assertEqual(bindings.external_nominal_method_result(reference, 'AddDays', ['double']),
                         ('', 'external::Example.Base'))
        self.assertIsNone(bindings.external_nominal_method_result(reference, 'AddDays', ['string']))
        self.assertIsNone(bindings.external_nominal_method_result(reference, 'AddDays', []))
        types[name] = info[:11] + ({'AddDays': ('@external::Example.Base', (('double',), ('long',)))},)
        self.assertIsNone(bindings.external_nominal_method_result(reference, 'AddDays', ['int']))
        types[name] = info
        del types['Example.Base']
        self.assertIsNone(bindings.external_nominal_method_result(reference, 'AddDays', ['int']))

    def test_external_scalar_method_requires_complete_exact_public_instance_overloads(self):
        name = 'Example.Generic' + chr(96) + '2'
        types = assembly_types(managed_fixture(generic=True, scalar_methods=True), {'ToString'})
        info = types[name]
        self.assertEqual(info[11]['ToString'], ('string', ((), ('string',), ('object',))))
        bindings = ReceiverBindings([], external_types=types)
        reference = '', 'external::' + name
        self.assertEqual(bindings.external_scalar_method_result(reference, 'ToString', ['string']), 'string')
        self.assertEqual(bindings.external_scalar_method_result(reference, 'ToString', []), 'string')
        self.assertIsNone(bindings.external_scalar_method_result(reference, 'ToString', ['int']))
        self.assertIsNone(bindings.external_scalar_method_result(reference, 'Missing', []))
        for variant in ('static', 'private', 'mixed', 'trailing', 'unknown'):
            with self.subTest(variant=variant):
                incomplete = assembly_types(managed_fixture(generic=True, scalar_methods=variant), {'ToString'})
                bindings.external_types = incomplete
                self.assertIsNone(bindings.external_scalar_method_result(reference, 'ToString', ['string']))
        bindings.external_types = types
        bindings.types.add(name)
        self.assertIsNone(bindings.external_scalar_method_result(reference, 'ToString', ['string']))

    def test_nominal_value_type_getter_requires_unique_exact_signature(self):
        names = {'StructValue', 'StaticStruct', 'PrivateStruct', 'TrailingStruct',
                 'IndexedStruct', 'AmbiguousStruct', 'ConflictStruct'}
        types = assembly_types(managed_fixture(generic=True, numeric_getters=True), names)
        name = 'Example.Generic' + chr(96) + '2'
        # The exact getter signature uses VALUETYPE, not CLASS.
        self.assertEqual(types[name][4], {'StructValue': '@external::Example.Point'})
        bindings = ReceiverBindings([], external_types=types)
        self.assertEqual(bindings.external_member(('', 'external::' + name), 'StructValue'),
                         '@external::Example.Point')
        for rejected in names - {'StructValue'}:
            self.assertIsNone(bindings.external_member(('', 'external::' + name), rejected))

    def test_public_instance_getter_types(self):
        types = assembly_types(managed_fixture(), {'Value', 'Child'})
        bindings = ReceiverBindings([], external_types=types)
        self.assertEqual(bindings.external_member(('', 'external::Example.Derived'), 'Value'), 'string')
        self.assertEqual(bindings.external_member(('', 'external::Example.Derived'), 'Child'), '@external::Example.Base')
        self.assertIsNone(bindings.external_member(('', 'external::Example.Derived'), 'Missing'))

    def test_metadata_and_base_types(self):
        types = assembly_types(managed_fixture(), {'Reserved'})
        self.assertEqual(types['Example.Base'], ('class', ('System.Object',), frozenset({'Reserved'}), 'object', {}, {}, (('int',),)))
        self.assertEqual(types['Example.Derived'], ('class', ('Example.Base', 'Example.IWork'), frozenset(), ''))
        self.assertEqual(types['Example.IWork'], ('interface', (), frozenset(), ''))
        self.assertEqual(types['Example.Point'], ('struct', ('System.ValueType',), frozenset(), ''))
        bindings = ReceiverBindings([], external_types=types)
        self.assertTrue(bindings.implicit_conversion('@external::Example.Derived', '@external::Example.Base'))
        self.assertTrue(bindings.implicit_conversion('@external::Example.Derived', '@external::Example.IWork'))
        self.assertFalse(bindings.implicit_conversion('@external::Example.Point', '@external::Example.Base'))
        self.assertTrue(bindings.external_extension_safe(('', 'external::Example.Derived'), 'Flag'))
        self.assertFalse(bindings.external_extension_safe(('', 'external::Example.Derived'), 'Reserved'))
        types['System.ValueType'] = ('class', ('System.Object',), frozenset(), '')
        types['System.Object'] = ('class', (), frozenset(), '')
        self.assertTrue(bindings.external_extension_safe(('', 'external::Example.Point'), 'Flag'))
        types['System.ValueType'] = ('class', ('System.Object',), frozenset({'Flag'}), '')
        self.assertFalse(bindings.external_extension_safe(('', 'external::Example.Point'), 'Flag'))
        types['Example.Base'] = ('class', ('System.Object',), frozenset({'Flag'}), 'object')
        self.assertFalse(bindings.external_extension_safe(('', 'external::Example.Derived'), 'Flag'))

    def test_generic_ancestry_reads_type_spec_variable_positions(self):
        types = assembly_types(managed_fixture(generic=True))
        generic = types['Example.Generic'+chr(96)+'2']
        self.assertEqual(generic[1], (None, None))
        self.assertEqual(generic[7], (('Example.Collection'+chr(96)+'1', (1,)),
                                      (('Example.IEnumerable'+chr(96)+'1', (0,)),)))
        self.assertEqual(types['Example.Closed'], ('class', (None,), frozenset(), ''))

    def test_nested_generic_ancestry_preserves_var_positions(self):
        tick = chr(96)
        generic = assembly_types(managed_fixture(generic=True, nested_ancestry=True))['Example.Generic'+tick+'2']
        self.assertEqual(generic[1], (None, None))
        self.assertEqual(generic[7], (('Example.Collection'+tick+'1', (1,)),
                                     (('Example.IEnumerable'+tick+'1', (('Example.Pair'+tick+'2', (0, 1)),)),)))
        invalid = assembly_types(managed_fixture(generic=True, nested_ancestry='mvar'))['Example.Generic'+tick+'2']
        self.assertEqual(invalid[7], (('Example.Collection'+tick+'1', (1,)), ()))

    def test_generic_getter_metadata_requires_exact_public_instance_var(self):
        names = {'Key', 'Value', 'OutOfRange', 'MethodVar', 'StaticVar', 'Private',
                 'Indexed', 'Trailing', 'Ambiguous', 'Conflict'}
        types = assembly_types(managed_fixture(generic=True, generic_getters=True), names)
        generic = types['Example.Generic' + chr(96) + '2']
        self.assertEqual(generic[7], (('Example.Collection' + chr(96) + '1', (1,)),
                                      (('Example.IEnumerable' + chr(96) + '1', (0,)),)))
        self.assertEqual(generic[8], {'Key': 0, 'Value': 1})
        self.assertFalse(generic[4])
        pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        info = ('struct', ('System.ValueType',), frozenset({'Key', 'Value'}), '', {}, {}, (),
                (None, ()), generic[8])
        bindings = ReceiverBindings([], external_types={pair: info})
        reference = ('', 'external::' + pair + '<#int,#string>')
        self.assertEqual(bindings.external_member(reference, 'Key'), 'int')
        self.assertEqual(bindings.external_member(reference, 'Value'), 'string')
        tuple_reference = ('', 'external::' + pair + '<tuple::<#string,#string>,tuple::<#int,#int>>')
        self.assertEqual(bindings.key_value_pair_getter_reference(tuple_reference, 'Key'),
                         ('', 'tuple::<#string,#string>'))
        self.assertEqual(bindings.key_value_pair_getter_reference(tuple_reference, 'Value'),
                         ('', 'tuple::<#int,#int>'))
        self.assertIsNone(bindings.external_member(tuple_reference, 'Key'))
        self.assertIsNone(bindings.key_value_pair_getter_reference(
            ('', 'external::' + pair + '<tuple::<#string,unknown>,#int>'), 'Value'))
        self.assertIsNone(bindings.external_member(reference, 'Missing'))
        self.assertIsNone(bindings.external_member(('', 'external::' + pair + '<#int,unknown>'), 'Key'))
        bindings.external_types[pair] = info[:-1] + ({'Key': 1, 'Value': 2},)
        self.assertEqual(bindings.external_member(reference, 'Key'), 'string')
        self.assertIsNone(bindings.external_member(reference, 'Value'))
        bindings.external_types[pair] = info[:-1]
        self.assertIsNone(bindings.external_member(reference, 'Key'))

    def test_generic_integer_indexer_requires_exact_public_int_signature(self):
        name = 'Example.Generic' + chr(96) + '2'
        members = {'op_Implicit'}
        info = assembly_types(managed_fixture(generic=True, generic_indexer='integer'), members)[name]
        self.assertEqual(info[17], 1)
        for mode in ('integer_trailing', 'integer_static', 'integer_ambiguous', 'mvar', 'ambiguous', True):
            info = assembly_types(managed_fixture(generic=True, generic_indexer=mode), members)[name]
            self.assertLess(len(info), 18, mode)

    def test_generic_indexer_requires_exact_single_var_signature(self):
        tick = chr(96)
        name = 'Example.Generic' + tick + '2'
        info = assembly_types(managed_fixture(generic=True, generic_indexer=True), {'Item'})[name]
        self.assertEqual(info[9], (1, 0))
        self.assertIsNone(info[3])
        for mode in ('mvar', 'trailing', 'static', 'ambiguous'):
            invalid = assembly_types(managed_fixture(generic=True, generic_indexer=mode), {'Item'})[name]
            self.assertLess(len(invalid), 10, mode)
        dictionary = 'System.Collections.Generic.Dictionary' + tick + '2'
        bindings = ReceiverBindings(['N.Item'], external_types={dictionary: info})
        ref = ('N.Caller', 'external::' + dictionary + '<#int,global::N.Item>')
        self.assertEqual(bindings.dictionary_indexer_reference(ref, '#int'), ('N.Caller', 'global::N.Item'))
        self.assertIsNone(bindings.dictionary_indexer_reference(ref, '#long'))
        self.assertIsNone(bindings.dictionary_indexer_reference(ref, '#string'))
        self.assertIsNone(bindings.dictionary_indexer_reference(
            ('N.Caller', 'external::' + dictionary + '<#int,unknown>'), '#int'))
        swapped = ('N.Caller', 'external::' + dictionary + '<#string,#int>')
        self.assertEqual(bindings.dictionary_indexer_reference(swapped, '#string'), ('N.Caller', '#int'))
        bindings.external_types[dictionary] = info[:9] + ((0, 1),)
        self.assertEqual(bindings.dictionary_indexer_reference(swapped, '#int'), ('N.Caller', '#string'))
        bindings.external_types[dictionary] = info[:9]
        self.assertIsNone(bindings.dictionary_indexer_reference(ref, '#int'))

    def test_activator_callback_metadata_excludes_unknown_or_object_overloads(self):
        names = {'CreateInstance', 'op_Implicit'}
        actual = assembly_types(managed_fixture(static_callback=True), names)['System.Activator']
        self.assertEqual(actual[28], {'CreateInstance': '@external::System.Type'})
        self.assertIsNone(actual[26])
        legacy = assembly_types(managed_fixture(static_callback='framework'), names)['System.Activator']
        self.assertEqual(legacy[28], {'CreateInstance': '@external::System.Type',
                                      'CreateInstanceOtherFormals': ('@external::System.ActivationContext',
                                                                    '@external::System.AppDomain')})
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', names, {'System.Activator': legacy}, set())
            self.assertEqual(cache.get('hash', names), ({'System.Activator': legacy}, set()))
        for variant in ('object', 'duplicate', 'generic', 'private'):
            actual = assembly_types(managed_fixture(static_callback=variant), names)['System.Activator']
            self.assertLess(len(actual), 29, variant)

    def test_external_static_nominal_member_metadata(self):
        names = {'Field', 'Choice', 'InstanceField', 'PrivateField', 'InstanceChoice', 'PrivateChoice'}
        info = assembly_types(managed_fixture(static_nominal=True), names)['Example.Base']
        self.assertEqual(info[21], {'Field': '@external::Example.Base', 'Choice': '@external::Example.Base'})
        self.assertIsNone(info[14])

    def test_external_scalar_getter_requires_exact_unique_public_signature(self):
        name = 'Example.Generic' + chr(96) + '2'
        expected = {'IntValue': 'int', 'LongValue': 'long', 'FloatValue': 'float',
                    'DoubleValue': 'double', 'DecimalValue': 'decimal', 'BoolValue': 'bool', 'CharValue': 'char'}
        rejected = {'ByteValue', 'StaticValue', 'PrivateValue', 'IndexedValue', 'TrailingValue',
                    'AmbiguousValue', 'ConflictValue'}
        types = assembly_types(managed_fixture(generic=True, numeric_getters=True), set(expected) | rejected)
        self.assertEqual(types[name][4], expected)
        bindings = ReceiverBindings([], external_types=types)
        reference = ('', 'external::' + name)
        for member, kind in expected.items():
            self.assertEqual(bindings.external_member(reference, member), kind)
        for member in rejected:
            self.assertIsNone(bindings.external_member(reference, member))

    def test_dictionary_nominal_external_value_requires_known_type(self):
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        metadata = {dictionary: ('class', ('System.Object',), frozenset({'Item'}), None,
                                  {}, {}, (), (None, ()), {}, (1, 0)),
                    'Lib.Value': ('class', ('System.Object',), frozenset(), '')}
        reference = ('N.Caller', 'external::' + dictionary + '<#string,external::Lib.Value>')
        bindings = ReceiverBindings([], external_types=metadata)
        self.assertEqual(bindings.dictionary_indexer_reference(reference, '#string'),
                         ('N.Caller', 'external::Lib.Value'))
        self.assertIsNone(bindings.dictionary_indexer_reference(reference, '#int'))
        self.assertIsNone(ReceiverBindings(['Lib.Value'], external_types=metadata).dictionary_indexer_reference(
            reference, '#string'))
        metadata.pop('Lib.Value')
        self.assertIsNone(bindings.dictionary_indexer_reference(reference, '#string'))

    def test_concurrent_dictionary_indexer_requires_nominal_exact_metadata(self):
        tick = chr(96)
        info = assembly_types(managed_fixture(generic=True, generic_indexer=True), {'Item'})['Example.Generic' + tick + '2']
        concurrent = 'System.Collections.Concurrent.ConcurrentDictionary' + tick + '2'
        fake = 'Example.ConcurrentDictionary' + tick + '2'
        bindings = ReceiverBindings(['N.Entry'], external_types={concurrent: info, fake: info})
        reference = ('N.Caller', 'external::' + concurrent + '<#string,global::N.Entry>')
        self.assertEqual(bindings.dictionary_indexer_reference(reference, '#string'), ('N.Caller', 'global::N.Entry'))
        self.assertIsNone(bindings.dictionary_indexer_reference(reference, '#int'))
        self.assertIsNone(bindings.dictionary_indexer_reference(
            ('N.Caller', 'external::' + fake + '<#string,global::N.Entry>'), '#string'))
        bindings.external_types[concurrent] = info[:9]
        self.assertIsNone(bindings.dictionary_indexer_reference(reference, '#string'))

    def test_generic_indexer_setter_requires_exact_void_var_signature(self):
        name = 'Example.Generic' + chr(96) + '2'
        info = assembly_types(managed_fixture(generic=True, generic_indexer=True, generic_setter=True), {'Item'})[name]
        self.assertEqual(info[9], (1, 0))
        self.assertEqual(info[10], (0, 1))
        for mode in ('mvar', 'nonvoid', 'trailing', 'static', 'ambiguous'):
            invalid = assembly_types(managed_fixture(generic=True, generic_indexer=True, generic_setter=mode), {'Item'})[name]
            self.assertEqual(invalid[9], (1, 0))
            self.assertLess(len(invalid), 11, mode)

    def test_external_indexer_key_requires_exact_metadata(self):
        types = assembly_types(managed_fixture(), {'Reserved'})
        bindings = ReceiverBindings([], external_types=types)
        reference = ('', 'external::Example.Derived')
        self.assertEqual(bindings.external_indexer(reference, 'int'), 'object')
        self.assertIsNone(bindings.external_indexer(reference, 'string'))
        self.assertIsNone(bindings.external_indexer(reference, 'long'))
        types['Example.Base'] = ('class', ('System.Object',), frozenset(), 'object')
        self.assertIsNone(bindings.external_indexer(reference, 'int'))
        self.assertEqual(bindings.external_indexer(reference), 'object')

    def test_nested_concurrent_dictionary_projection_requires_exact_closed_slots_and_cli_proof(self):
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache
        dictionary = 'System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2'
        collection = 'System.Collections.Generic.ICollection' + chr(96) + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        enumerator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        proof = {'Values': (collection, (1,)), 'Keys': (collection, (0,)),
                 'GetEnumerator': (enumerator, ((pair, (0, 1)),))}
        info = ('class', ('System.Object',), frozenset({'Values', 'Keys', 'GetEnumerator'}), '',
                {}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None, False, frozenset(),
                None, None, {}, None, {}, {}, None, {}, {}, {}, None, proof)
        types = {dictionary: info,
                 collection: ('interface', (None,), frozenset(), '', {}, {}, (), (None, ((enumerable, (0,)),))),
                 enumerable: ('interface', (), frozenset(), ''),
                 enumerator: ('interface', (), frozenset({'Current'}), '', {}, {}, (), (None, ()), {'Current': 0}),
                 pair: ('struct', (), frozenset({'Key', 'Value'}), '', {}, {}, (), (None, ()), {'Key': 0, 'Value': 1})}
        bindings = ReceiverBindings(['N.Store+Entry'], external_types=types)
        nested = 'external::' + dictionary + '<#string,global::N.Store.Entry>'
        reference = ('N.Store', 'external::' + dictionary + '<#string,' + nested + '>')
        values = bindings.concurrent_dictionary_projection_reference(reference, 'Values')
        self.assertEqual(values, ('N.Store', 'external::' + collection + '<' + nested + '>'))
        self.assertEqual(bindings.external_interface_sequence_element(values, None), nested)
        self.assertEqual(bindings.concurrent_dictionary_projection_reference(reference, 'Keys'),
                         ('N.Store', 'external::' + collection + '<#string>'))
        self.assertEqual(bindings.concurrent_dictionary_foreach_reference(reference),
                         ('N.Store', 'external::' + pair + '<#string,' + nested + '>'))
        self.assertEqual(bindings.key_value_pair_getter_reference(
            bindings.concurrent_dictionary_foreach_reference(reference), 'Value'), ('N.Store', nested))
        self.assertIsNone(bindings.concurrent_dictionary_projection_reference(
            ('N.Store', 'external::' + dictionary + '<#string,!T>'), 'Values'))
        self.assertIsNone(bindings.concurrent_dictionary_projection_reference(
            ('N.Store', 'external::' + dictionary + '<#string,external::Missing`1<#int>>'), 'Values'))
        types[dictionary] = info[:27] + ({'Values': (collection, (0,))},)
        self.assertIsNone(bindings.concurrent_dictionary_projection_reference(reference, 'Values'))
        self.assertIsNone(bindings.concurrent_dictionary_foreach_reference(reference))
        types[dictionary] = info
        types[enumerator] = types[enumerator][:8]
        self.assertIsNone(bindings.concurrent_dictionary_foreach_reference(reference))
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', {'Values'}, {dictionary: info}, set())
            self.assertEqual(cache.get('hash', {'Values'}), ({dictionary: info}, set()))

    def test_framework_data_row_signature_cache_preserves_exact_rows_and_rejects_corruption(self):
        import json
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache
        from csharp_assembly_types import ExtensionInventory
        owner = 'System.Data.DataRowExtensions'
        slots = ({}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None, None, frozenset(),
                 None, None, {}, None, {}, {}, None, {}, {}, {}, None, {}, {}, {}, {})
        signatures = ((1, '$0', ('System.Data.DataRow', '#string')),
                      (1, '$0', ('System.Data.DataRow', '#int')))
        info = ('class', ('System.Object',), frozenset({'Field'}), '') + slots + ({'Field': signatures},)
        inventory = ExtensionInventory()
        for _ in signatures:
            inventory.record('Field', 'System.Data')
            inventory.exact_shapes['Field'].append('System.Data|' + owner)
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', {'Field'}, {owner: info}, inventory)
            found, recovered = cache.get('hash', {'Field'})
            self.assertEqual(found[owner][31]['Field'], signatures)
            self.assertEqual(recovered.namespace_map(), inventory.namespace_map())
            self.assertEqual(recovered.exact_shapes, inventory.exact_shapes)
            # A hash-valid malformed signature must not be reused.
            key = cache._key('hash', {'Field'})
            payload = db.execute('SELECT payload FROM assembly_metadata').fetchone()[0]
            data = json.loads(payload)
            data[0][owner][31]['Field'][0][0] = True
            changed = json.dumps(data)
            db.execute('UPDATE assembly_metadata SET payload=?,payload_hash=? WHERE dll_hash=? AND selection=? AND engine=?',
                       (changed, cache._integrity(key, changed), *key))
            self.assertIsNone(cache.get('hash', {'Field'}))

    def test_oftype_requires_scoped_signature_and_exact_owner_list_slot(self):
        import json
        from unittest.mock import patch
        from tree_sitter import Language, Parser
        import tree_sitter_c_sharp
        from csharp_extension_binding import ExtensionBindings
        path = Path(__file__).with_name('tests') / 'binding' / 'linq_oftype_tolist_open_owner.json'
        types = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                 for name, (kind, bases, members, indexer, *rest) in json.loads(path.read_text()).items()}
        owner = 'N.XList' + chr(96) + '1'
        bindings = ReceiverBindings(['N.Base', owner], external_types=types)
        bindings.kinds['N.Base'] = 'class'
        bindings.type_parameters[owner] = ('T',)
        bindings.extension_bindings = ExtensionBindings()
        raw = b'namespace N { class XList<T> { void M() { var list = Items.OfType<Base>(); } } }'
        root = Parser(Language(tree_sitter_c_sharp.language())).parse(raw).root_node
        def find(node, kind):
            if node.type == kind:
                return node
            for child in node.named_children:
                found = find(child, kind)
                if found:
                    return found
            return None
        call, method = find(root, 'invocation_expression'), find(root, 'method_declaration')
        source = call.child_by_field_name('function').child_by_field_name('expression')
        list_type = 'external::System.Collections.Generic.List' + chr(96) + '1<!T>'
        row = '@' + list_type, False, True, True, True, False
        bindings.scalar_members[(owner, 'Items')] = row
        with patch.object(bindings, 'implicit_member', return_value=('member', (owner, 'Items'))):
            self.assertEqual(bindings.oftype_source_list_reference(source, method, owner, raw, 'utf-8', {}), (owner, list_type))
            bindings.scalar_members[(owner, 'Items')] = ('@' + list_type.replace('!T', '!U'), *row[1:])
            self.assertIsNone(bindings.oftype_source_list_reference(source, method, owner, raw, 'utf-8', {}))
            bindings.scalar_members[(owner, 'Items')] = (row[0], True, *row[2:])
            self.assertIsNone(bindings.oftype_source_list_reference(source, method, owner, raw, 'utf-8', {}))
            bindings.scalar_members[(owner, 'Items')] = row
        obj = types['System.Object']
        with patch.object(bindings, 'oftype_source_list_reference', return_value=(owner, list_type)), patch.object(
                bindings, 'value_type', return_value='@global::N.Base'), patch.object(
                bindings, 'linq_framework_import_available', return_value=True), patch.object(
                bindings, 'grouped_linq_namespaces', return_value={'', 'N', 'System.Linq'}):
            expected = (owner, 'external::System.Collections.Generic.IEnumerable' + chr(96) + '1<global::N.Base>')
            self.assertEqual(bindings.linq_oftype_sequence_reference(call, method, owner, raw, 'utf-8', {}), expected)
            changed = list(obj)
            changed[26] = dict(obj[26], OfType=('System.Linq', 'Outside'))
            changed[29] = dict(obj[29], OfType=tuple(obj[29]['OfType']) + ('Outside|Outside.Ext',))
            types['System.Object'] = tuple(changed)
            self.assertEqual(bindings.linq_oftype_sequence_reference(call, method, owner, raw, 'utf-8', {}), expected)
            changed[26] = dict(obj[26], OfType=('System.Linq', 'N'))
            changed[29] = dict(obj[29], OfType=tuple(obj[29]['OfType']) + ('N|N.Ext',))
            types['System.Object'] = tuple(changed)
            self.assertIsNone(bindings.linq_oftype_sequence_reference(call, method, owner, raw, 'utf-8', {}))
            types['System.Object'] = obj
            queryable = types['System.Linq.Queryable']
            types['System.Linq.Queryable'] = queryable[:30] + ({'OfType': ('Unknown', 'Unknown')},)
            self.assertIsNone(bindings.linq_oftype_sequence_reference(call, method, owner, raw, 'utf-8', {}))
            types['System.Linq.Queryable'] = queryable
            bindings.source_extension_names.add('OfType')
            bindings.extension_bindings.methods['OfType'] = [('N', ('N.Extensions', 'Case.cs', 1, 1))]
            self.assertIsNone(bindings.linq_oftype_sequence_reference(call, method, owner, raw, 'utf-8', {}))

    def test_grouped_todictionary_excludes_only_exact_visible_table_class_receivers(self):
        import json
        from csharp_extension_binding import ExtensionBindings
        path = Path(__file__).with_name('tests') / 'binding' / 'linq_grouped_todictionary_source_collisions.json'
        types = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                 for name, (kind, bases, members, indexer, *rest) in json.loads(path.read_text()).items()}
        bindings = ReceiverBindings(['N.Cookie'], external_types=types)
        extensions = bindings.extension_bindings = ExtensionBindings()
        bindings.source_extension_names.add('ToDictionary')
        reference = ('N.Cookie', 'external::System.Collections.Generic.IEnumerable' + chr(96) + '1<global::N.Cookie>')
        visible = {'', 'N', 'E', 'System.Linq'}

        def row(namespace, receiver, line):
            return namespace, ('E.Extensions', 'Case.cs', line, 1), None, 2, False, None, True, receiver, False, 2, None

        table = row('E', '@external::System.Data.DataTable', 1)
        view = row('E', '@external::System.Data.DataView', 2)
        extensions.methods['ToDictionary'] = [table, view, row('Other', None, 3)]
        self.assertTrue(bindings.source_grouped_dictionary_extensions_absent(reference, visible))
        self.assertFalse(bindings.source_grouped_dictionary_extensions_absent(reference, visible | {'Other'}))
        for receiver in (None, '@external::System.Object', '@external::System.Collections.Generic.IEnumerable' + chr(96) + '1<global::N.Cookie>',
                         '@global::N.Cookie', '@external::Unknown.Class'):
            extensions.methods['ToDictionary'] = [table, view, row('E', receiver, 3)]
            self.assertFalse(bindings.source_grouped_dictionary_extensions_absent(reference, visible))
        extensions.methods['ToDictionary'] = [table, view]
        bindings.types.add('System.Data.DataTable')
        self.assertFalse(bindings.source_grouped_dictionary_extensions_absent(reference, visible))
        bindings.types.remove('System.Data.DataTable')
        self.assertFalse(bindings.source_grouped_dictionary_extensions_absent(('N.Cookie', 'external::System.Data.DataTable'), visible))
        extensions.methods.clear()
        self.assertFalse(bindings.source_grouped_dictionary_extensions_absent(reference, visible))
        extensions.methods['ToDictionary'] = [table, view]
        bindings.source_extension_inventory_complete = False
        self.assertFalse(bindings.source_grouped_dictionary_extensions_absent(reference, visible))

    def test_interface_dictionary_foreach_requires_exact_generic_enumerator_and_pair(self):
        import json
        path = Path(__file__).with_name('tests') / 'binding' / 'source_indexer_interface_dictionary_cast.json'
        types = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                 for name, (kind, bases, members, indexer, *rest) in json.loads(path.read_text()).items()}
        bindings = ReceiverBindings(['N.Record'], external_types=types)
        prefix = 'System.Collections.Generic.'
        dictionary = prefix + 'IDictionary' + chr(96) + '2'
        pair = prefix + 'KeyValuePair' + chr(96) + '2'
        enumerable = prefix + 'IEnumerable' + chr(96) + '1'
        enumerator = prefix + 'IEnumerator' + chr(96) + '1'
        source = ('N.Record', 'external::' + dictionary + '<#string,#object>')
        self.assertEqual(bindings.interface_dictionary_foreach_reference(source),
                         ('N.Record', 'external::' + pair + '<#string,#object>'))
        for definition, slot, value in ((dictionary, 2, frozenset({'GetEnumerator'})),
                                         (enumerable, 13, None), (enumerator, 8, {'Current': 1})):
            original = types[definition]
            types[definition] = original[:slot] + (value,) + original[slot + 1:]
            self.assertIsNone(bindings.interface_dictionary_foreach_reference(source))
            types[definition] = original
        self.assertIsNone(bindings.interface_dictionary_foreach_reference(
            ('N.Record', 'external::' + dictionary + '<#string,!0>')))

    def test_static_array_foreach_metadata_cache_exact_identity(self):
        import json
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache, _decode
        path = Path(__file__).with_name('tests') / 'binding' / 'extension_selected_source_static_array_foreach.json'
        name = 'System.Array'
        payload = {name: json.loads(path.read_text())[name]}
        types, _ = _decode(json.dumps([payload, None, None, None]), False)
        self.assertEqual(types[name][52], {'ForEach': True})
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', set(), types, None)
            self.assertEqual(cache.get('hash', set()), (types, None))
        for invalid in ({'ForEach': False}, {'ForEach': 1}, {'Other': True}, {'ForEach': None}):
            changed = json.loads(json.dumps(payload))
            changed[name][52] = invalid
            with self.assertRaises(ValueError):
                _decode(json.dumps([changed, None, None, None]), False)
        for conflict in ('OtherType','NestedMember','MissingMethod'):
            changed = json.loads(json.dumps(payload))
            if conflict == 'OtherType':
                changed['OtherType'] = changed.pop(name)
            elif conflict == 'NestedMember':
                changed[name][15].append('ForEach')
            else:
                changed[name][2].remove('ForEach')
            with self.assertRaises(ValueError):
                _decode(json.dumps([changed, None, None, None]), False)

    def test_concrete_list_action_metadata_cache_roundtrip_and_strict_slot(self):
        import json
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache, _decode
        path = Path(__file__).with_name('tests') / 'binding' / 'closed_list_property_instance_action.json'
        name = 'System.Collections.Generic.List' + chr(96) + '1'
        payload = {name: json.loads(path.read_text())[name]}
        types, _ = _decode(json.dumps([payload, None, None, None]), False)
        self.assertEqual(types[name][39], {'ForEach': 0})
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', set(), types, None)
            self.assertEqual(cache.get('hash', set()), (types, None))
        for invalid in ({'ForEach': False}, {'ForEach': 1}, {'Other': 0}, {'ForEach': None}):
            changed = json.loads(json.dumps(payload))
            changed[name][39] = invalid
            with self.assertRaises(ValueError):
                _decode(json.dumps([changed, None, None, None]), False)

    def test_grouped_anonymous_projection_metadata_cache_strict_slots(self):
        import json
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache
        path = Path(__file__).with_name('tests') / 'binding' / 'anonymous_grouped_data_row.json'
        grouping = 'System.Linq.IGrouping' + chr(96) + '2'
        enumerable = 'System.Linq.Enumerable'
        selected = json.loads(path.read_text())
        from csharp_assembly_cache import _decode
        # Real reference signatures were selected into this fixture.
        payload = {name: selected[name] for name in (grouping, enumerable)}
        types, _ = _decode(json.dumps([payload, None, None, None]), False)
        self.assertEqual(types[grouping][34], {'Key': 0})
        self.assertEqual(len(types[enumerable][34]['Count']), 2)
        self.assertEqual(len(types[enumerable][34]['OrderBy']), 2)
        with sqlite3.connect(':memory:') as db:
            cache = AssemblyMetadataCache(db)
            cache.put('hash', set(), types, None)
            self.assertEqual(cache.get('hash', set()), (types, None))
        for invalid in (False, 1, None):
            changed = json.loads(json.dumps(payload))
            changed[grouping][34]['Key'] = invalid
            with self.assertRaises(ValueError):
                _decode(json.dumps([changed, None, None, None]), False)
        changed = json.loads(json.dumps(payload))
        changed[enumerable][34]['Count'][0][0] = True
        with self.assertRaises(ValueError):
            _decode(json.dumps([changed, None, None, None]), False)

    def test_grouped_linq_requires_unique_signature_and_exact_element_slot(self):
        import json
        from unittest.mock import patch
        path = Path(__file__).with_name('tests') / 'binding' / 'linq_grouped_coalesced_source_members.json'
        types = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                 for name, (kind, bases, members, indexer, *rest) in json.loads(path.read_text()).items()}
        bindings = ReceiverBindings(['N.Cookie'], external_types=types)
        bindings.kinds['N.Cookie'] = 'class'
        owner = 'N.Cookie'
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        grouping = 'System.Linq.IGrouping' + chr(96) + '2'
        reference = owner, 'external::' + list_name + '<global::N.Cookie>'
        grouped = owner, 'external::' + grouping + '<#string,global::N.Cookie>'
        expected = (2, enumerable + '<' + grouping + '<$1,$0>>',
                    (enumerable + '<$0>', 'System.Func' + chr(96) + '2<$0,$1>'))
        self.assertEqual(bindings.grouping_element_reference(grouped), (owner, 'global::N.Cookie'))
        original = types[grouping]
        types[grouping] = original[:7] + ((None, ((enumerable, (0,)),)),) + original[8:]
        self.assertIsNone(bindings.grouping_element_reference(grouped))
        types[grouping] = original
        obj = types['System.Object']
        with patch.object(bindings, 'linq_operation_available', return_value=True), patch.object(
                bindings, 'grouped_linq_namespaces', return_value={'', 'N', 'System.Linq'}):
            self.assertTrue(bindings.grouped_linq_signature_proof(None, reference, 'GroupBy', expected, owner, b'', 'utf-8'))
            signatures = types['System.Linq.Enumerable']
            proofs = dict(signatures[32]); proofs['GroupBy'] = tuple(r for r in proofs['GroupBy'] if len(r[2]) != 2)
            types['System.Linq.Enumerable'] = signatures[:32] + (proofs,)
            self.assertFalse(bindings.grouped_linq_signature_proof(None, reference, 'GroupBy', expected, owner, b'', 'utf-8'))
            types['System.Linq.Enumerable'] = signatures
            inventory = dict(obj[29]); inventory['GroupBy'] = tuple(inventory['GroupBy']) + ('System.Linq|Unknown.Extension',)
            types['System.Object'] = obj[:29] + (inventory,)
            self.assertFalse(bindings.grouped_linq_signature_proof(None, reference, 'GroupBy', expected, owner, b'', 'utf-8'))
            types['System.Object'] = obj
            self.assertFalse(bindings.grouped_linq_signature_proof(None, reference, 'GroupBy',
                (2, enumerable + '<$0>', expected[2]), owner, b'', 'utf-8'))

    def test_grouped_linq_block_selector_rejects_extra_statement_and_wrong_local(self):
        from unittest.mock import patch
        from tree_sitter import Language, Parser
        import tree_sitter_c_sharp
        parser = Parser(Language(tree_sitter_c_sharp.language()))
        bindings = ReceiverBindings(['N.Cookie'])
        owner = 'N.Cookie'
        element = owner, 'global::N.Cookie'
        group = owner, 'external::System.Linq.IGrouping' + chr(96) + '2<#string,global::N.Cookie>'
        sequence = owner, 'external::System.Collections.Generic.IEnumerable' + chr(96) + '1<' + group[1] + '>'

        def check(body, expected):
            raw = ('namespace N { class C { void M() { var rows = groups.Select(g => {' + body + '}); } } }').encode()
            root = parser.parse(raw).root_node
            def find(node, kind):
                if node.type == kind:
                    return node
                for child in node.named_children:
                    found = find(child, kind)
                    if found:
                        return found
                return None
            invocation, method = find(root, 'invocation_expression'), find(root, 'method_declaration')
            with patch.object(bindings, 'grouped_linq_grouping_sequence', return_value=sequence), patch.object(
                    bindings, 'framework_select_parameter_reference', return_value=group, create=True), patch.object(
                    bindings, 'grouping_element_reference', return_value=element), patch.object(
                    bindings, 'grouped_linq_element_result', return_value=element):
                self.assertEqual(bool(bindings.prove_grouped_linq_select_result(invocation, method, owner, raw, 'utf-8', {})), expected)

        check('var exact = g.FirstOrDefault(c => c.Name == key); return exact ?? g.First();', True)
        check('var exact = g.FirstOrDefault(c => c.Name == key); exact = another; return exact ?? g.First();', False)
        check('var exact = g.FirstOrDefault(c => c.Name == key); return another ?? g.First();', False)
        check('var exact = g.FirstOrDefault(c => c.Name == key); return exact ?? another.First();', False)

        raw = b'class C { void M() { var map = items.ToDictionary(item => item.Name); } }'
        root = parser.parse(raw).root_node
        def find(node, kind):
            if node.type == kind:
                return node
            for child in node.named_children:
                result = find(child, kind)
                if result is not None:
                    return result
            return None
        expression, method = find(root, 'lambda_expression'), find(root, 'method_declaration')
        with patch.object(bindings, 'grouped_linq_parameter_reference', return_value=None), patch.object(
                bindings, 'linq_operation_available') as legacy:
            self.assertIsNone(bindings.linq_parameter(expression, method, owner, raw, 'utf-8', {}))
            legacy.assert_not_called()

    def test_linq_scalar_interface_list_requires_exact_unique_cli_overloads(self):
        import json
        from unittest.mock import patch
        from tree_sitter import Language, Parser
        import tree_sitter_c_sharp
        from csharp_extension_binding import ExtensionBindings
        path = Path(__file__).with_name('tests') / 'binding' / 'external_nested_dictionary_keys_tolist.json'
        types = {name: (kind, tuple(bases), frozenset(members), indexer, *rest)
                 for name, (kind, bases, members, indexer, *rest) in json.loads(path.read_text()).items()}
        bindings = ReceiverBindings(['N.C'], external_types=types)
        bindings.extension_bindings = ExtensionBindings()
        raw = b'using System.Linq; namespace N { class C { void M() { foreach (var key in keys.ToList()) {} } } }'
        root = Parser(Language(tree_sitter_c_sharp.language())).parse(raw).root_node
        def find(node, kind):
            if node.type == kind:
                return node
            for child in node.named_children:
                found = find(child, kind)
                if found:
                    return found
            return None
        call, method = find(root, 'invocation_expression'), find(root, 'method_declaration')
        obj = types['System.Object']
        ref = ('N.C', 'external::System.Collections.Generic.ICollection' + chr(96) + '1<#string>')
        with patch.object(bindings, 'external_expression_reference', return_value=ref), patch.object(
                bindings, 'linq_framework_import_available', return_value=True):
            self.assertEqual(bindings.linq_scalar_interface_list_element(call, method, 'N.C', raw, 'utf-8', {}),
                             ('N.C', '#string'))
            for proof in (None, (), ('System.Linq.Enumerable', None),
                          ('System.Linq.Enumerable', 'System.Linq.Enumerable'),
                          ('System.Linq.Enumerable', 'Unknown.Extension')):
                types['System.Object'] = obj[:29] + ({'ToList': proof},)
                self.assertIsNone(bindings.linq_scalar_interface_list_element(call, method, 'N.C', raw, 'utf-8', {}))
            types['System.Object'] = obj
            scoped = list(obj)
            scoped[26] = {'ToList': ('Outside', 'System.Linq')}
            scoped[29] = {'ToList': ('Outside|Outside.Ext|?', 'System.Linq|System.Linq.Enumerable|standard',
                                    'System.Linq|System.Linq.ParallelEnumerable|standard')}
            scoped[22] = frozenset({'ToList'})
            types['System.Object'] = tuple(scoped)
            self.assertEqual(bindings.linq_scalar_interface_list_element(call, method, 'N.C', raw, 'utf-8', {}),
                             ('N.C', '#string'))
            scoped[26] = {'ToList': ('N', 'System.Linq')}
            scoped[29] = {'ToList': ('N|N.Ext|?', 'System.Linq|System.Linq.Enumerable|standard',
                                    'System.Linq|System.Linq.ParallelEnumerable|standard')}
            types['System.Object'] = tuple(scoped)
            self.assertIsNone(bindings.linq_scalar_interface_list_element(call, method, 'N.C', raw, 'utf-8', {}))
            scoped[29] = {'ToList': (None, 'System.Linq|System.Linq.Enumerable|standard')}
            types['System.Object'] = tuple(scoped)
            self.assertIsNone(bindings.linq_scalar_interface_list_element(call, method, 'N.C', raw, 'utf-8', {}))
            types['System.Object'] = obj
            types.pop('System.Linq.ParallelQuery' + chr(96) + '1')
            self.assertIsNone(bindings.linq_scalar_interface_list_element(call, method, 'N.C', raw, 'utf-8', {}))

    def test_source_implicit_zero_extensions_exclude_only_proven_inapplicable_candidates(self):
        from tree_sitter import Language, Parser
        import tree_sitter_c_sharp
        from csharp_extension_binding import ExtensionBindings
        parser = Parser(Language(tree_sitter_c_sharp.language()))
        bindings = ReceiverBindings([])
        extensions = bindings.extension_bindings = ExtensionBindings()
        bindings.source_extension_names.add('ToList')

        def add(namespace, signature, line):
            raw = ('static class E { ' + signature + ' => null; }').encode()
            tree = parser.parse(raw)
            method = tree.root_node.named_children[0].child_by_field_name('body').named_children[0]
            owner = namespace + '.E'
            location = owner, 'Case.cs', line, 1
            extensions.add_method(owner, 'ToList', location, method, raw, 'utf-8', bindings, {})
            return location

        first = add('Visible', 'public static object ToList<T>(this DataTable table) where T:class', 1)
        second = add('Visible', 'public static object ToList(this Type type, DataRow row)', 2)
        other = add('Outside', 'public static object ToList(this object value)', 3)
        self.assertIn(first, extensions.implicit_zero_inapplicable)
        self.assertIn(second, extensions.implicit_zero_inapplicable)
        self.assertNotIn(other, extensions.implicit_zero_inapplicable)
        self.assertTrue(bindings.source_implicit_zero_extension_absent('ToList', {'', 'Visible', 'System.Linq'}))
        self.assertFalse(bindings.source_implicit_zero_extension_absent('ToList', {'', 'Visible', 'Outside', 'System.Linq'}))
        third = add('Visible', 'public static object ToList<T>(this IEnumerable<T> value)', 4)
        self.assertNotIn(third, extensions.implicit_zero_inapplicable)
        self.assertFalse(bindings.source_implicit_zero_extension_absent('ToList', {'', 'Visible', 'System.Linq'}))
        bindings.source_extension_inventory_complete = False
        self.assertFalse(bindings.source_implicit_zero_extension_absent('ToList', {'', 'System.Linq'}))

    def test_embedded_foreach_if_out_declaration_is_true_branch_only(self):
        from tree_sitter import Language, Parser
        import tree_sitter_c_sharp
        parser = Parser(Language(tree_sitter_c_sharp.language()))
        bindings = ReceiverBindings([])

        def check(condition, expected):
            raw = ('class C { void M() { foreach (var p in values) if (' + condition +
                   ') Use(entry); else Use(entry); Use(entry); } }').encode()
            root = parser.parse(raw).root_node
            def find(node, kind):
                if node.type == kind:
                    return node
                for child in node.named_children:
                    found = find(child, kind)
                    if found:
                        return found
                return None
            statement = find(root, 'if_statement')
            method = find(root, 'method_declaration')
            true_use = find(statement.child_by_field_name('consequence'), 'argument').named_children[0]
            false_use = find(statement.child_by_field_name('alternative'), 'argument').named_children[0]
            after = method.child_by_field_name('body').named_children[-1]
            after_use = find(after, 'argument').named_children[0]
            self.assertEqual(bool(bindings.visible_out_declaration(true_use, method, raw, 'utf-8')), expected)
            self.assertIsNone(bindings.visible_out_declaration(false_use, method, raw, 'utf-8'))
            self.assertIsNone(bindings.visible_out_declaration(after_use, method, raw, 'utf-8'))

        check('p.TryGetValue(key, out var entry)', True)
        check('guard && p.TryGetValue(key, out var entry)', False)
        check('p.TryGetValue(key, ref entry)', False)

    def test_nested_concurrent_dictionary_call_proof_requires_exact_key_and_out(self):
        from unittest.mock import patch
        from tree_sitter import Language, Parser
        import tree_sitter_c_sharp
        dictionary = 'System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2'
        proof = {'TryGetValue': (0, 1), 'GetOrAdd': (0, 1)}
        info = ('class', ('System.Object',), frozenset(proof), '',
                {}, {}, (), (None, ()), {}, None, None, {}, frozenset(), None, False, frozenset(),
                None, None, {}, None, {}, {}, None, {}, {}, {}, None, proof)
        bindings = ReceiverBindings(['N.Entry'], external_types={dictionary: info})
        owner = 'N.Entry'
        ref = (owner, 'external::' + dictionary + '<#string,global::N.Entry>')
        parser = Parser(Language(tree_sitter_c_sharp.language()))

        def call_nodes(source):
            tree = parser.parse(source)
            def find(node, kind):
                if node.type == kind:
                    return node
                for child in node.named_children:
                    found = find(child, kind)
                    if found:
                        return found
                return None
            return find(tree.root_node, 'invocation_expression'), find(tree.root_node, 'declaration_expression')

        raw = b'class C { void M() { map.TryGetValue("key", out var entry); } }'
        invocation, declaration = call_nodes(raw)
        with patch.object(bindings, 'external_expression_reference', return_value=ref), patch(
                'csharp_extension_binding.dictionary_key_reference', return_value='#string'):
            self.assertEqual(bindings.concurrent_dictionary_out_value(
                invocation, declaration, None, owner, raw, 'utf-8', {}), '@global::N.Entry')
            self.assertIsNone(bindings.concurrent_dictionary_out_value(
                invocation, invocation, None, owner, raw, 'utf-8', {}))
            bindings.external_types[dictionary] = info[:27] + ({'TryGetValue': (1, 0)},)
            self.assertIsNone(bindings.concurrent_dictionary_out_value(
                invocation, declaration, None, owner, raw, 'utf-8', {}))
            bindings.external_types[dictionary] = info
        with patch.object(bindings, 'external_expression_reference', return_value=ref), patch(
                'csharp_extension_binding.dictionary_key_reference', return_value='#int'):
            self.assertIsNone(bindings.concurrent_dictionary_out_value(
                invocation, declaration, None, owner, raw, 'utf-8', {}))
        with patch.object(bindings, 'external_expression_reference', return_value=ref), patch(
                'csharp_extension_binding.dictionary_key_reference', return_value='#string'):
            self.assertIsNone(bindings.concurrent_dictionary_factory_reference(
                invocation, None, owner, raw, 'utf-8', {}))

    def test_inherited_interface_indexer_requires_unique_complete_declaration(self):
        info = ('interface', (), frozenset(), 'object', {}, {}, (('int',), ('string',)))
        types = {
            'Base': info,
            'Left': ('interface', ('Base',), frozenset(), ''),
            'Right': ('interface', ('Base',), frozenset(), ''),
            'Diamond': ('interface', ('Left', 'Right'), frozenset(), ''),
        }
        bindings = ReceiverBindings([], external_types=types)
        reference = ('', 'external::Diamond')
        self.assertEqual(bindings.external_indexer(reference, 'int'), 'object')
        self.assertEqual(bindings.external_indexer(reference, 'string'), 'object')
        self.assertIsNone(bindings.external_indexer(reference, 'long'))
        types['Right'] = info
        self.assertIsNone(bindings.external_indexer(reference, 'int'))
        types['Right'] = ('interface', ('Missing',), frozenset(), '')
        self.assertIsNone(bindings.external_indexer(reference, 'int'))

    def test_verified_external_array_return_overloads(self):
        types = assembly_types(managed_fixture(), {'Find', 'Mixed', 'Static'})
        bindings = ReceiverBindings([], external_types=types)
        reference = ('', 'external::Example.Derived')
        self.assertEqual(bindings.external_array_result(reference, 'Find', []), '@external::Example.Base')
        self.assertEqual(bindings.external_array_result(reference, 'Find', ['string']), '@external::Example.Base')
        self.assertIsNone(bindings.external_array_result(reference, 'Find', ['int']))
        self.assertIsNone(bindings.external_array_result(reference, 'Mixed', []))
        self.assertIsNone(bindings.external_array_result(reference, 'Static', []))
        self.assertIsNone(bindings.external_array_result(reference, 'Missing', []))

    def test_opt_in_metadata_cache_exact_hash_selection_and_corruption(self):
        import json
        import sqlite3
        from unittest.mock import patch
        from csharp_assembly_cache import AssemblyMetadataCache

        with tempfile.TemporaryDirectory() as directory, sqlite3.connect(':memory:') as db:
            root = Path(directory)
            assembly = root / 'Example.dll'
            assembly.write_bytes(managed_fixture(generic=True, generic_getters=True))
            project = root / 'Example.csproj'
            items = [{'Identity': assembly.name}, {'Identity': str(assembly)}]
            names = {'Value', 'Find'}
            expected = reference_types(items, project, names)
            # Reference evidence keys use canonical paths. Windows temporary
            # directory names can contain an 8.3 short-name component.
            assembly_key = str(assembly.resolve())
            self.assertEqual(expected[1], {assembly_key: hashlib.sha256(assembly.read_bytes()).hexdigest()})
            cache = AssemblyMetadataCache(db)
            with patch('csharp_assembly_types.assembly_types', wraps=assembly_types) as decode:
                self.assertEqual(reference_types(items, project, names, cache), expected)
                self.assertEqual(decode.call_count, 1)
                self.assertEqual(reference_types(items, project, set(reversed(sorted(names))), cache), expected)
                self.assertEqual(decode.call_count, 1)
                with_names = names | {'Key'}
                self.assertEqual(reference_types(items, project, with_names, cache),
                                 reference_types(items, project, with_names))
                self.assertEqual(decode.call_count, 3)
                # Corrupt integrity digest: recompute from the DLL.
                db.execute("UPDATE assembly_metadata SET payload='{}'")
                self.assertEqual(reference_types(items, project, names, cache), expected)
                self.assertEqual(decode.call_count, 4)
                # A structurally malformed payload with a matching digest
                # must also miss, not enter semantic binding.
                digest = expected[1][assembly_key]
                key = cache._key(digest, names)
                bad = json.dumps([{'Example.Derived':['class', [], [], '', {'Value':[]} ]}, [], {}])
                db.execute('UPDATE assembly_metadata SET payload=?,payload_hash=? WHERE dll_hash=? AND selection=? AND engine=?',
                           (bad, cache._integrity(key,bad), *key))
                self.assertEqual(reference_types(items, project, names, cache), expected)
                self.assertEqual(decode.call_count, 5)
                # Changed bytes at the same path produce a distinct key.
                assembly.write_bytes(managed_fixture(generic=True, generic_getters=True, generic_indexer=True))
                changed = reference_types(items, project, names)
                self.assertNotEqual(changed[1], expected[1])
                self.assertEqual(reference_types(items, project, names, cache), changed)
                self.assertEqual(decode.call_count, 7)
                # Alias-only entries are excluded before the cache lookup.
                self.assertEqual(reference_types([{'Identity':assembly.name,'Aliases':'local'}], project, names, cache), ({}, {}))
                self.assertEqual(decode.call_count, 7)
                second = root / 'Duplicate.dll'
                second.write_bytes(assembly.read_bytes())
                duplicate = reference_types(items + [{'Identity':second.name}], project, names, cache)
                self.assertEqual(duplicate[0], {})
                self.assertEqual(len(duplicate[1]), 2)
                self.assertEqual(decode.call_count, 7)

    def test_metadata_cache_rejects_dll_mutation_during_cache_lookup(self):
        import sqlite3
        from unittest.mock import patch
        from csharp_assembly_cache import AssemblyMetadataCache
        with tempfile.TemporaryDirectory() as directory, sqlite3.connect(':memory:') as db:
            root = Path(directory)
            dll = root / 'Example.dll'
            dll.write_bytes(managed_fixture())
            items, names = [{'Identity':dll.name}], {'Find'}
            cache = AssemblyMetadataCache(db)
            expected = reference_types(items, root/'A.csproj', names, cache)
            self.assertTrue(expected[0])
            original_get = cache.get
            def mutate_after_lookup(*args):
                hit = original_get(*args)
                self.assertIsNotNone(hit)
                with dll.open('r+b') as stream:
                    stream.seek(-1, 2)
                    original = stream.read(1)
                    stream.seek(-1, 2)
                    stream.write(bytes([original[0] ^ 1]))
                return hit
            with patch.object(cache, 'get', side_effect=mutate_after_lookup):
                self.assertEqual(reference_types(items, root/'A.csproj', names, cache), ({}, {}))

    def test_extension_namespace_inventory_exact_method_owners(self):
        from csharp_assembly_types import ExtensionInventory
        expected = {'Render': ('Library.First', 'Library.Second'), 'GlobalOnly': ('',)}
        raw = extension_namespace_fixture()
        legacy = set()
        assembly_types(raw, {'Render'}, legacy)
        scoped = ExtensionInventory()
        assembly_types(raw, {'Render'}, scoped)
        self.assertEqual(scoped, legacy)
        self.assertEqual(scoped.namespace_map(), expected)
        for variant in ('nested', 'unknown_namespace', 'marker'):
            raw = extension_namespace_fixture(**{variant: True})
            legacy, scoped = set(), ExtensionInventory()
            assembly_types(raw, {'Render'}, legacy)
            assembly_types(raw, {'Render'}, scoped)
            self.assertEqual(scoped, legacy)
            if variant == 'nested':
                self.assertEqual(scoped.namespace_map(), {**expected, 'NestedOnly': None})
            elif variant == 'unknown_namespace':
                self.assertEqual(scoped.namespace_map(), {'Render': None, 'GlobalOnly': ('',)})
            else:
                self.assertIsNone(scoped.namespace_map(), variant)
            self.assertEqual(None in legacy, variant == 'marker')

    def test_local_marker_inventory_proves_only_exact_static_extension_names(self):
        from csharp_assembly_types import ExtensionInventory
        for variant, expected in (
                ('unused', {'VisitLegacy': ('Library',)}),
                ('static', {'VisitLegacy': ('Library',), 'VisitModern': ('Library',)})):
            raw = local_extension_marker_fixture(variant)
            legacy, scoped = set(), ExtensionInventory()
            assembly_types(raw, {'VisitLegacy','VisitModern'}, legacy)
            assembly_types(raw, {'VisitLegacy','VisitModern'}, scoped)
            self.assertEqual(scoped, legacy)
            self.assertEqual(scoped.namespace_map(), expected)
        # Exact-shape analyses must treat a marked modern method as
        # a competitor, never as a legacy signature proof.
        scoped = ExtensionInventory()
        assembly_types(local_extension_marker_fixture('linq_name'), {'Cast'}, scoped)
        self.assertEqual(scoped.namespace_map(), {'VisitLegacy': ('Library',), 'Cast': ('Library',)})
        self.assertEqual(scoped.exact_shapes['Cast'], [None])
        # Actual C#14 property/instance/generic forms and malformed local
        # marker ownership are not assumed to be ordinary static methods.
        for variant in ('type_target', 'property_target', 'unknown_ctor', 'memberref_ctor',
                        'bad_payload', 'wrong_marker', 'bad_group', 'bad_nesting',
                        'duplicate_nesting', 'instance', 'generic', 'no_impl',
                        'bad_receiver', 'bad_ctor', 'bad_method_list'):
            scoped = ExtensionInventory()
            assembly_types(local_extension_marker_fixture(variant), (), scoped)
            self.assertIn(None, scoped, variant)
            self.assertIsNone(scoped.namespace_map(), variant)

    def test_extension_namespace_uncertainty_is_sticky_only_for_exact_name(self):
        from csharp_assembly_types import ExtensionInventory
        known, uncertain = ExtensionInventory(), ExtensionInventory()
        known.record('ForEach', 'Library.One')
        known.record('Other', 'Library.One')
        uncertain.record('Other', None)
        uncertain.record('Other', 'Library.Two')
        uncertain.record('Another', 'Library.Two')
        for first, second in ((known, uncertain), (uncertain, known)):
            merged = ExtensionInventory()
            merged.merge(first)
            merged.merge(second)
            self.assertEqual(merged.namespace_map(), {
                'ForEach': ('Library.One',), 'Other': None, 'Another': ('Library.Two',)})
            # A genuinely incomplete table/namespace inventory must
            # continue blocking the whole scoped proof.
            broken = ExtensionInventory()
            broken.scope_complete = False
            merged.merge(broken)
            self.assertIsNone(merged.namespace_map())

    def test_extension_namespace_inventory_preserves_cache_and_global_slot(self):
        import json
        import sqlite3
        from csharp_assembly_cache import AssemblyMetadataCache
        with tempfile.TemporaryDirectory() as directory, sqlite3.connect(':memory:') as db:
            root = Path(directory)
            dll = root/'Example.dll'
            dll.write_bytes(extension_namespace_fixture())
            items, names = [{'Identity':dll.name}], {'Render'}
            cache = AssemblyMetadataCache(db)
            fresh = reference_types(items, root/'A.csproj', names)
            self.assertEqual(fresh[0]['System.Object'][22], frozenset({'Render','GlobalOnly'}))
            self.assertEqual(fresh[0]['System.Object'][26],
                             {'Render': ('Library.First','Library.Second'), 'GlobalOnly': ('',)})
            cold = reference_types(items, root/'A.csproj', names, cache)
            warm = reference_types(items, root/'A.csproj', names, cache)
            self.assertEqual(fresh, cold)
            self.assertEqual(cold, warm)
            self.assertEqual(cache.hits, 1)
            key = cache._key(fresh[1][str(dll.resolve())],names)
            payload = db.execute('SELECT payload FROM assembly_metadata').fetchone()[0]
            rows, global_names, namespaces, exact_shapes = json.loads(payload)
            del namespaces['Render'] # complete inventory cannot omit a global name
            corrupt = json.dumps([rows, global_names, namespaces, exact_shapes])
            db.execute('UPDATE assembly_metadata SET payload=?,payload_hash=? WHERE dll_hash=? AND selection=? AND engine=?',
                       (corrupt, cache._integrity(key, corrupt), *key))
            self.assertEqual(reference_types(items, root/'A.csproj', names, cache), fresh)
            self.assertEqual(cache.hits, 1)
            self.assertEqual(cache.misses, 2)
            # Unproved scoped inventory stays None after cache reuse; global
            # inventory still lists every extension method from the assembly.
            dll.write_bytes(extension_namespace_fixture(nested=True))
            nested = reference_types(items, root/'A.csproj', names, cache)
            self.assertEqual(nested[0]['System.Object'][26],
                             {'Render': ('Library.First','Library.Second'), 'GlobalOnly': ('',), 'NestedOnly': None})
            self.assertIn('NestedOnly', nested[0]['System.Object'][22])
            self.assertEqual(reference_types(items, root/'A.csproj', names, cache), nested)
            self.assertEqual(cache.hits, 2)

    def test_cached_assembly_extension_inventory_keeps_incomplete_marker(self):
        import sqlite3
        from unittest.mock import patch
        from csharp_assembly_cache import AssemblyMetadataCache
        with tempfile.TemporaryDirectory() as directory, sqlite3.connect(':memory:') as db:
            root = Path(directory)
            paths = [root / 'A.dll', root / 'B.dll']
            paths[0].write_bytes(managed_fixture())
            paths[1].write_bytes(managed_fixture(generic=True))
            items = [{'Identity':str(path)} for path in paths]
            def decode(data, names, inventory):
                if bytes(data) == paths[0].read_bytes():
                    inventory.add('Visible')
                    return {'System.Object': ('class', (), frozenset(), '')}
                inventory.add(None)
                return {}
            cache = AssemblyMetadataCache(db)
            with patch('csharp_assembly_types.assembly_types', side_effect=decode) as mock:
                cold = reference_types(items, root/'A.csproj', {'Call'}, cache)
                warm = reference_types(items, root/'A.csproj', {'Call'}, cache)
                self.assertEqual(cold, warm)
                self.assertIsNone(warm[0]['System.Object'][22])
                self.assertEqual(mock.call_count, 2)
                clean = reference_types(items[:1], root/'A.csproj', {'Call'}, cache)
                self.assertEqual(clean[0]['System.Object'][22], frozenset({'Visible'}))
                self.assertEqual(mock.call_count, 2)

    def test_reference_hashes_and_invalid_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assembly = root / 'Example.dll'
            assembly.write_bytes(managed_fixture())
            types, hashes = reference_types([{'Identity': assembly.name}], root / 'Example.csproj')
            self.assertIn('Example.Derived', types)
            self.assertEqual(hashes[str(assembly.resolve())], hashlib.sha256(assembly.read_bytes()).hexdigest())
            (root / 'Invalid.dll').write_bytes(b'invalid')
            self.assertEqual(reference_types([{'Identity': 'Invalid.dll'}], root / 'Example.csproj'), ({}, {}))
            self.assertEqual(reference_types([{'Identity': 'Missing.dll'}], root / 'Example.csproj'), ({}, {}))


if __name__ == '__main__':
    unittest.main()
