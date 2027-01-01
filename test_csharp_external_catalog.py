"""Bounded CLI identity catalog; no .NET runtime required for guard tests."""
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import unittest
import uuid

from csharp_external_catalog import external_member_catalog


def fixture(assembly='Tiny', unknown=False, forward=False, broken_getter=False,
            optional=False, private_overload=False, static=False, self_nominal=False, wrong_self_ref=False, self_formal_only=False):
    strings, blobs = bytearray(b'\0'), bytearray(b'\0')
    def string(value):
        offset = len(strings)
        strings.extend(value.encode() + b'\0')
        return offset
    def blob(value):
        offset = len(blobs)
        blobs.extend(bytes([len(value)]) + value)
        return offset
    module, owner, ns, method, getter, prop, asm, arg = map(
        string, ('Tiny.dll', 'Thing', 'Example', 'Read', 'get_Size', 'Size', assembly, 'arg'))
    getter_sig = blob(b'\x20\x00\x08')
    convention = b'\x00' if static else b'\x20'
    sig0 = blob(convention + b'\x00\x08')
    sig1 = blob(convention + (b'\x01\x08\x13\x00' if unknown else b'\x01\x08\x08'))
    if self_nominal:
        self_sig = b'\x11\x08'  # TypeDef row 2, VALUETYPE
        result_sig = b'\x01' if self_formal_only else self_sig
        sig0 = blob(convention + b'\x00' + result_sig)
        sig1 = blob(convention + b'\x01' + result_sig + (b'\x11\x09' if wrong_self_ref else self_sig))
    psig = blob(b'\x28\x00\x08')
    rows = {
        0: [struct.pack('<HHHHH', 0, module, 1, 0, 0)],
        2: [struct.pack('<IHHHHH', 0, string('<Module>'), 0, 0, 1, 1)],
        32: [struct.pack('<IHHHHIHHH', 0x8004, 1, 0, 0, 0, 0, 0, asm, 0)],
    }
    if forward:
        # The requested exported/forwarded owner is a blocker even if a
        # concrete definition appears in another exact reference.
        rows[39] = [struct.pack('<IIHHH', 0x00200001, 0, owner, ns, 0)]
    else:
        if self_nominal:
            # Real top-level TypeRef with AssemblyRef scope. A same-name
            # TypeRef in a signature must not be treated as the own TypeDef.
            rows[1] = [struct.pack('<HHH', 6, string('ValueType'), string('System')),
                       struct.pack('<HHH', 6, owner, ns)]
            rows[35] = [struct.pack('<HHHHIHHHH', 4, 0, 0, 0, 0, 0, string('Core'), 0, 0)]
        rows[2].append(struct.pack('<IHHHHH', 1, owner, ns, 5 if self_nominal else 0, 1, 1))
        rows[6] = [struct.pack('<IHHHHH', 0, 0, flags, name, sig, start)
                   for flags, name, sig, start in ((6 | (0x10 if static else 0), method, sig0, 1),
                                                  ((1 if private_overload else 6) | (0x10 if static else 0), method, sig1, 1),
                                                  (0x806, getter, getter_sig, 2))]
        rows[8] = [struct.pack('<HHH', 0x10 if optional else 0, 1, arg)]
        rows[21] = [struct.pack('<HH', 2, 1)]
        rows[23] = [struct.pack('<HHH', 0, prop, psig)]
        rows[24] = [struct.pack('<HHH', 2, 2 if broken_getter else 3, 3)]
    valid = sum(1 << t for t in rows)
    tables = bytearray(struct.pack('<IBBBBQQ', 0, 2, 0, 0, 1, valid, 0))
    for t in sorted(rows):
        tables.extend(struct.pack('<I', len(rows[t])))
    for t in sorted(rows):
        for row in rows[t]:
            tables.extend(row)
    mvid = uuid.UUID('12345678-1234-4321-1234-123456789abc').bytes_le
    version = b'v4.0.30319\0\0'
    header = bytearray(b'BSJB' + struct.pack('<HHII', 1, 1, 0, len(version)) + version)
    streams = [(b'#~\0\0', tables), (b'#Strings\0\0\0\0', strings),
               (b'#Blob\0\0\0', blobs), (b'#GUID\0\0\0', mvid)]
    header.extend(struct.pack('<HH', 0, len(streams)))
    start = len(header) + sum(8 + len(name) for name, _ in streams)
    for name, data in streams:
        header.extend(struct.pack('<II', start, len(data)) + name)
        start += len(data)
    metadata = header + b''.join(data for _, data in streams)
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
    return bytes(data)


class ExternalCatalogTests(unittest.TestCase):
    def catalog(self, *fixtures, **kwargs):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            items = []
            for i, data in enumerate(fixtures):
                path = root / f'tiny{i}.dll'
                path.write_bytes(data)
                items.append({'FullPath': str(path)})
            return external_member_catalog(items, root/'Fixture.csproj',
                kwargs.get('requests', {'Example.Thing': ['Read', 'Size', 'Missing']}))

    def test_exact_methods_and_property_tokens(self):
        data = fixture()
        result = self.catalog(data)
        self.assertEqual([row['MetadataToken'] for row in result['Members']],
                         [0x06000001, 0x06000002, 0x17000001])
        self.assertEqual(result['Members'][2]['GetterMetadataToken'], 0x06000003)
        self.assertEqual(result['Members'][1]['DocumentationId'], 'M:Example.Thing.Read(System.Int32)')
        self.assertEqual(result['Members'][0]['ModuleMvid'], '12345678-1234-4321-1234-123456789abc')
        self.assertEqual(result['Members'][0]['DefiningReference']['Sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(result['Unresolved'][0]['MetadataName'], 'Missing')

    def test_duplicate_owner_and_forwarder_fail_closed(self):
        for second, reason in ((fixture(assembly='Other'), 'ambiguous_owner'),
                               (fixture(assembly='Facade', forward=True), 'forwarded_owner')):
            with self.subTest(reason=reason):
                result = self.catalog(fixture(), second)
                self.assertFalse(result['Members'])
                self.assertEqual({row['Reason'] for row in result['Unresolved']}, {reason})

    def test_unsupported_signature_and_wrong_getter_association(self):
        result = self.catalog(fixture(unknown=True, broken_getter=True))
        self.assertFalse(result['Members'])
        self.assertEqual(len(result['Unresolved']), 3)

    def test_invalid_reference_fails_catalog(self):
        with self.assertRaises(ValueError):
            self.catalog(fixture(), b'not a CLI reference')

    def test_real_reference_when_supplied(self):
        for variable, identity in (('XANY_CATALOG_NET9_REFERENCE', 'System.Runtime'),
                                   ('XANY_CATALOG_NET48_REFERENCE', 'mscorlib')):
            reference = os.environ.get(variable)
            if not reference:
                continue
            with self.subTest(reference=identity):
                result = external_member_catalog([{'FullPath': reference}], Path('Fixture.csproj'),
                    {'System.String': ['Substring', 'Length', 'Concat'], 'System.IO.Stream': ['Position']})
                self.assertEqual(len(result['Members']), 4)
                self.assertTrue(all(row['AssemblyIdentity'].startswith(identity+',') for row in result['Members']))
                self.assertEqual({row['DocumentationId'] for row in result['Members']},
                    {'P:System.IO.Stream.Position', 'P:System.String.Length', 'M:System.String.Substring(System.Int32)',
                     'M:System.String.Substring(System.Int32,System.Int32)'})
                self.assertEqual(result['Unresolved'][0]['MetadataName'], 'Concat')
                position = next(row for row in result['Members'] if row['MetadataOwner'] == 'System.IO.Stream')
                self.assertTrue(position['SetterIsPublic'])
                self.assertEqual(position['ReturnType'], 'System.Int64')
                self.assertEqual(position['SetterMetadataToken'] >> 24, 6)


if __name__ == '__main__':
    unittest.main()
