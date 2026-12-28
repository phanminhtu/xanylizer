import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from project_evidence import assembly_evidence, pe_info, project_evidence


def managed_pe(pe64=False):
    data = bytearray(1024)
    def put(fmt, offset, *values):
        struct.pack_into('<' + fmt, data, offset, *values)

    data[:2] = b'MZ'
    put('I', 0x3c, 0x80)
    data[0x80:0x84] = b'PE\0\0'
    put('HH', 0x84, 0x8664 if pe64 else 0x14c, 1)
    optional_size = 240 if pe64 else 224
    put('H', 0x94, optional_size)
    put('H', 0x98, 0x20b if pe64 else 0x10b)
    directory = 0x98 + (112 if pe64 else 96)
    put('I', directory - 4, 16)
    put('II', directory + 14 * 8, 0x2000, 72)
    put('IIII', 0x98 + optional_size + 8, 0x200, 0x2000, 0x200, 0x200)
    put('II', 0x208, 0x2040, 64)
    data[0x240:0x244] = b'BSJB'
    version = b'v4.0.30319\0'
    put('I', 0x24c, len(version))
    data[0x250:0x250 + len(version)] = version
    return data


class ProjectEvidenceTests(unittest.TestCase):
    def test_pe_headers(self):
        for pe64, machine in [(False, '0x14c'), (True, '0x8664')]:
            with self.subTest(pe64=pe64):
                data = managed_pe(pe64)
                self.assertEqual(pe_info(data), {'format': 'managed_pe', 'machine': machine,
                                                 'metadata_version': 'v4.0.30319'})
                data[0x240] = 0
                self.assertEqual(pe_info(data)['format'], 'invalid_pe')
        self.assertEqual(pe_info(b'MZ')['format'], 'invalid_pe')
        self.assertEqual(pe_info(b'text')['format'], 'not_pe')

    def test_project_conditions_and_assemblies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('''<Project Sdk="Microsoft.NET.Sdk">
<PropertyGroup Condition="'$(Configuration)' == 'Debug'"><TargetFramework>net9.0</TargetFramework></PropertyGroup>
<ItemGroup><PackageReference Include="Pkg" Version="1.2" />
<Reference Include="A"><HintPath>lib\\A.dll</HintPath></Reference>
<Reference Include="B"><HintPath>$(Lib)/B.dll</HintPath></Reference>
<Compile Include="**/*.cs" Condition="Exists('a.cs')" /></ItemGroup>
<Import Project="extra.props" Condition="Exists('extra.props')" />
</Project>''', encoding='utf-8')
            (root / 'lib').mkdir()
            binary = bytes(managed_pe())
            (root / 'lib/A.dll').write_bytes(binary)
            result = project_evidence(project, root)
            self.assertFalse(result['evaluated'])
            self.assertEqual(result['properties'][0]['conditions'], ["'$(Configuration)' == 'Debug'"])
            self.assertEqual(result['items'][0]['metadata'][0]['value'], '1.2')
            self.assertEqual(result['assemblies'][0]['sha256'], hashlib.sha256(binary).hexdigest())
            self.assertEqual(result['assemblies'][0]['format'], 'managed_pe')
            self.assertEqual(result['assemblies'][1]['status'], 'unevaluated')
            self.assertEqual(assembly_evidence(root / 'missing.dll', root)['status'], 'missing')
            self.assertEqual(assembly_evidence(root.parent / 'other.dll', root)['status'], 'outside_root')
            output = subprocess.check_output([sys.executable, str(Path(__file__).with_name('xanylizer.py')),
                                              'project-evidence', str(project), '--root', str(root)])
            self.assertEqual(json.loads(output), result)

    def test_invalid_project(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Other />', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'MSBuild'):
                project_evidence(project)
            with self.assertRaisesRegex(ValueError, 'outside'):
                project_evidence(project, root / 'other')

    def test_msbuild_evidence_matches_project_without_claiming_freshness(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            export = root / 'msbuild.json'
            data = {'Properties': {'MSBuildProjectFullPath': str(project), 'Configuration': 'Debug',
                                   'Unrelated': 'ignored'},
                    'Items': {'Compile': [{'Identity': 'A.cs', 'FullPath': str(root / 'A.cs'),
                                           'Unrelated': 'ignored'}]}}
            export.write_text(json.dumps(data), encoding='utf-8-sig')
            result = project_evidence(project, root, evaluated=export)['msbuild_evidence']
            self.assertFalse(result['freshness_verified'])
            self.assertNotIn('Unrelated', result['properties'])
            self.assertNotIn('Unrelated', result['items']['Compile'][0])
            self.assertEqual(result['items']['Compile'][0]['Identity'], 'A.cs')
            data['Properties']['MSBuildProjectFullPath'] = str(root / 'B.csproj')
            export.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'different project'):
                project_evidence(project, evaluated=export)
            data['Properties']['MSBuildProjectFullPath'] = str(project)
            data['Items']['Compile'] = [{}]
            export.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Invalid MSBuild items'):
                project_evidence(project, evaluated=export)
            export.write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Properties and Items'):
                project_evidence(project, evaluated=export)


if __name__ == '__main__':
    unittest.main()
